# -*- coding: utf-8 -*-
r"""v1.2.90: an unanswered permission prompt must read as "no answer", never as "denied".

Owner, 2026-11-13: "make it if it times out then it reports that it timed out, was no answer, so it
does not 'think' I denied it, so it knows it is still open (but not to spam asking over and over,
but put it in the end summary that it was an unresolved question)."

Measured before fixing. Both modals collapsed the two cases into one:
  Tk   (deskpilot.py)  `if not answered: return False`
  web  (web_main.py)   `return choice in ("always","allow","yes","true")`
and the caller returned `_denial_text(name)` for both - whose text literally says *"This is a
decision, not a technical failure... the user declined the action"*. So stepping away for five
minutes made the model believe it had been refused.

⚠ THE SECURITY DIRECTION IS UNCHANGED AND IS PINNED HERE: a timeout still grants nothing. Only the
explanation differs. A test that only checked the new wording would not notice if someone made
timeout return True.

The attribute lists in the stubs below are derived from the method bodies as measured, not guessed:
`_ask_permission_modal` touches _closed, _stop_event, _dialogs, _win, _await_user_begin/_end and
_permission_preview; `_finish_turn_ui` touches the ones named in _TurnFinishStub.
"""
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import threading

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

fail = []
ok = 0


def check(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail.append(name)
        print("FAIL %s%s" % (name, ("  <- " + str(extra)[:240]) if extra else ""))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="permto_"))
os.environ["DESKPILOT_DATA_DIR"] = str(tmp)
import deskpilot as app

app.SETTINGS_FILE = tmp / "s.json"
app.CHATS_FILE = tmp / "c.json"
DS = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
WM = (HERE / "web_main.py").read_text(encoding="utf-8", errors="replace")

print("=== 1. the two texts exist and say different things ===")
check("_no_answer_text exists", hasattr(app, "_no_answer_text"))
na = app._no_answer_text("run_shell") if hasattr(app, "_no_answer_text") else ""
dn = app._denial_text("run_shell") if hasattr(app, "_denial_text") else ""
check("both name the tool", "run_shell" in na and "run_shell" in dn, (na[:80], dn[:80]))
check("the two strings are NOT the same", na and dn and na != dn)
check("denial still reads as a refusal", "DENIED" in dn, dn[:120])
check("no-answer says it timed out unanswered",
      "timed out" in na and "unanswered" in na, na[:160])
check("no-answer explicitly retracts the refusal reading",
      "NOT a refusal" in na, na[:200])
check("no-answer does NOT contain the denial's 'user declined' framing",
      "declined" not in na and "DENIED" not in na, na[:200])

print("\n=== 2. SECURITY: a timeout still grants nothing (wording must not leak permission) ===")
check("no-answer states the tool was not run",
      "was not run" in na and "nothing changed on disk" in na, na[:200])
check("no-answer still forbids routing around it via another tool",
      "another tool" in na, na[:240])
check("no-answer forbids re-asking this turn (the anti-spam instruction)",
      "Do not re-ask" in na, na[:240])
# The grant decision is made by the RETURN VALUE, not the text. Pinned at source level: the
# timeout branch must return the no-answer text WITHOUT any path that grants.
caller = DS[DS.find('if perm == "ask" and not _b3_skip:'):]
caller = caller[:caller.find("\n        # ")] if "\n        # " in caller else caller[:1400]
check("caller: timeout branch returns _no_answer_text", "_no_answer_text(name)" in caller,
      caller[:200])
check("caller: explicit denial still returns _denial_text", "_denial_text(name)" in caller)
check("caller: the timeout flag drives the branch (not a guess)",
      '_dec.get("timeout")' in caller, caller[:220])
# Since agent-team Batch B the cap reads the per-context list (_ctx_unanswered: the lead's
# _unanswered_prompts, or an agent's own). This check used to look for "_unanswered_prompts",
# found nothing (-1), and "-1 < anything" passed with the cap deleted (found by the full gate).
_cap = caller.find("if name in (self._ctx_unanswered() or []):")
_cap_ret = caller.find("return _no_answer_text(name)", _cap) if _cap >= 0 else -1
check("caller: the cap is checked BEFORE opening a modal",
      0 <= _cap < caller.find("_ask_permission_modal") and
      0 < _cap_ret - _cap < 120,
      "the per-turn cap is missing, or a second modal would open first")

print("\n=== 3. the web modal distinguishes timeout from Stop (the shipped path) ===")
import web_main


class _Dlg:
    """Stands in for web_dialogs.DialogRouter. askpermission returns None for BOTH a cancel and
    a timeout - which is exactly why the modal has to consult closed/stop_event itself."""
    def __init__(self, answer):
        self.answer = answer
        self.calls = 0

    def askpermission(self, title, preview, _cancel=None):
        self.calls += 1
        return self.answer


class _Ev:
    """Stands in for threading.Event. _finish_turn_ui calls .clear() on it, so the stub needs
    more than is_set() - the first run died on AttributeError inside the real teardown."""
    def __init__(self, set_it=False):
        self._s = set_it

    def is_set(self):
        return self._s

    def clear(self):
        self._s = False

    def set(self):
        self._s = True


def web_modal(answer, closed=False, stopped=False):
    w = web_main.WebApp.__new__(web_main.WebApp)
    w._closed = closed
    w._stop_event = _Ev(stopped)
    w._dialogs = _Dlg(answer)
    w._win = object()
    w._began = []
    w._ended = []
    w._await_user_begin = lambda: w._began.append(1)
    w._await_user_end = lambda: w._ended.append(1)
    w._permission_preview = lambda n, a: "preview"
    dec = {}
    got = web_main.WebApp._ask_permission_modal(w, "run_shell", {}, dec)
    return got, dec, w


got, dec, w = web_modal(None)
check("no answer -> refused (nothing granted)", got is False, (got, dec))
check("no answer -> decision['timeout'] set", dec.get("timeout") is True, dec)
check("the prompt was actually shown (await-user bracketed it)",
      w._began and w._ended, (w._began, w._ended))

got, dec, _ = web_modal(None, stopped=True)
check("Stop -> refused", got is False)
check("Stop is NOT reported as a timeout (turn is ending anyway)",
      "timeout" not in dec, dec)

got, dec, _ = web_modal(None, closed=True)
check("app close -> refused and not a timeout",
      got is False and "timeout" not in dec, dec)

got, dec, _ = web_modal("always")
check("Allow-always -> granted", got is True, (got, dec))
check("and not flagged as a timeout", "timeout" not in dec, dec)

got, dec, _ = web_modal("allow")
check("Allow -> granted, no timeout flag", got is True and "timeout" not in dec, (got, dec))

got, dec, _ = web_modal("deny")
check("explicit Deny -> refused and NOT a timeout",
      got is False and "timeout" not in dec, dec)

print("\n=== 4. the Tk modal sets the same flag ===")
tk_seg = DS[DS.find("def _ask_permission_modal"):]
tk_seg = tk_seg[:tk_seg.find("\n    def ")]
check("Tk modal marks decision['timeout'] on an unanswered wait",
      'decision["timeout"] = True' in tk_seg)
# Agent-team Batch B: the closed-or-stopping test is a predicate bound on the ASKING thread
# (_perm_cancel_fn: closed or Stop for the lead, closed or its own cancel for an agent).
check("and only when neither closed nor stopping",
      re.search(r"not \(self\._closed or self\._stop_event\.is_set\(\)\)", tk_seg) is not None
      or ("not (_pc())" in tk_seg and "_perm_cancel_fn" in tk_seg))

print("\n=== 5. per-turn reset and the cap ===")
check("_unanswered_prompts is reset at turn start",
      re.search(r"self\._unanswered_prompts: List\[str\] = \[\]", DS) is not None)
# Reset must be in the worker, not send_message: the worker is the only path that always runs.
i = DS.find("self._unanswered_prompts: List[str] = []")
encl = DS[:i].rfind("\n    def ")
fn = DS[encl:encl + 80].strip()
check("the reset lives in the worker (handoff/retry paths included)",
      "_chat_worker_inner" in fn, fn[:90])

print("\n=== 6. the unresolved line reaches the footer, live and replay ===")
m = {"ts": "Nov 13, 2026 - 06:22:00", "dur": 12.0, "toks": 3400, "unans": ["run_shell"]}
foot = app.turn_footer_text(m)
check("footer names the unresolved tool", "unresolved" in foot and "run_shell" in foot, foot)
check("footer still carries dur and toks alongside it",
      "took 12.0s" in foot and "3.4k tok" in foot, foot)
check("no unresolved list -> no unresolved fragment",
      "unresolved" not in app.turn_footer_text({"dur": 1.0, "toks": 10}))
check("empty list -> no fragment either",
      "unresolved" not in app.turn_footer_text({"dur": 1.0, "unans": []}))
many = app.turn_footer_text({"unans": ["t%d" % i for i in range(9)]})
check("long lists are truncated, not spammed", "t0, t1" in many and " +3" in many, many)

print("\n=== 7. 'unans' never goes on the wire ===")
check("unans is in APP_LOCAL_MSG_KEYS", "unans" in app.APP_LOCAL_MSG_KEYS,
      app.APP_LOCAL_MSG_KEYS)
out = app._prepare_request_messages(
    [{"role": "assistant", "content": "hi", "unans": ["run_shell"], "dur": 3.0}])
check("a stored assistant message is stripped before sending",
      "unans" not in out[0] and "dur" not in out[0], out[0])
check("its content survives the strip", out[0].get("content") == "hi", out[0])

print("\n=== 8. the stamp lands BEFORE the save (else it never persists) ===")


class _Btn:
    def configure(self, **kw):
        raise app.tk.TclError


class _TurnFinishStub:
    """Only what _finish_turn_ui touches, so the real method can be driven headlessly."""
    def __init__(self, msgs):
        self._closed = False
        self._run_chat_id = "cid"
        self.current_chat_id = "cid"
        self._turn_done_unseen = None
        self._last_chats_save = 0.0
        self._busy = True
        self._stop_event = _Ev()
        self._reasoning_sid = "x"
        self._unanswered_prompts = ["run_shell", "write_local_file", "run_shell"]
        self.chats = {"chats": {"cid": {"messages": msgs}}}
        self.send_btn = _Btn()

    def _on_chat_state_change(self):
        pass

    def _flush_pending_client_invalidate(self):
        pass

    def _set_status(self, s=None):
        pass

    def _collapse_reasoning_sections(self):
        pass

    def _refresh_revert_button(self):
        pass

    # _finish_turn_ui builds the Send button's command=self.send_message, and that attribute is
    # read BEFORE configure() is called - so the stub needs it even though configure() raises.
    def send_message(self):
        pass


saved = {}
msgs = [{"role": "user", "content": "go"},
        {"role": "assistant", "content": "done", "dur": 4.0}]
stub = _TurnFinishStub(msgs)
_real_save = app.save_chats


def _spy(chats, *a, **k):
    # Snapshot what WOULD hit disk, so ordering is proved rather than asserted from source.
    saved["deep"] = json.loads(json.dumps(chats))
    return _real_save(chats, *a, **k)


app.save_chats = _spy
try:
    app.DeskpilotApp._finish_turn_ui(stub)
finally:
    app.save_chats = _real_save

saved_asst = [m for m in saved.get("deep", {}).get("chats", {}).get("cid", {}).get("messages", [])
              if m.get("role") == "assistant"]
check("the assistant message carried 'unans' at save time (stamp precedes save)",
      saved_asst and "unans" in saved_asst[0], saved_asst)
check("duplicates collapsed and sorted",
      saved_asst and saved_asst[0].get("unans") == ["run_shell", "write_local_file"],
      saved_asst[0].get("unans") if saved_asst else None)
check("the turn still released _busy (teardown not broken by the new code)",
      stub._busy is False, stub._busy)

# A turn with nothing unresolved must not gain an empty key.
saved.clear()
stub2 = _TurnFinishStub([{"role": "assistant", "content": "x"}])
stub2._unanswered_prompts = []
app.save_chats = _spy
try:
    app.DeskpilotApp._finish_turn_ui(stub2)
finally:
    app.save_chats = _real_save
a2 = [m for m in saved.get("deep", {}).get("chats", {}).get("cid", {}).get("messages", [])
      if m.get("role") == "assistant"]
check("clean turn gains no unans key", a2 and "unans" not in a2[0], a2)

print("\n=== 9. the footer survives a save/reload round trip ===")
if a2 is not None and saved_asst:
    txt = app.turn_footer_text(saved_asst[0])
    check("replayed footer shows the unresolved tools", "unresolved" in txt and "run_shell" in txt,
          txt)

import shutil
shutil.rmtree(tmp, ignore_errors=True)

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "PERM TIMEOUT OK", ok, len(fail)))
for n in fail:
    print("  - %s" % n)
sys.exit(1 if fail else 0)
