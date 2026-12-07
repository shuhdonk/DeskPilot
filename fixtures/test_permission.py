# -*- coding: utf-8 -*-
r"""The permission modal: the code that decides whether a tool is allowed to run.

This is the one path where being wrong is not a cosmetic bug. If the web override returns
True when it should return False, a mutating shell command runs without anyone approving
it. So the rules being asserted are all "refuse" rules:

  R1  no window to ask in            -> refuse
  R2  turn already stopped/closed    -> refuse, without even asking
  R3  the user answers No            -> refuse
  R4  the user answers Yes           -> allow (and ONLY then)
  R5  nobody answers (timeout)       -> refuse
  R6  Stop pressed while it is open  -> refuse promptly, not after the timeout
  R7  the text shown is the app's own _permission_preview(), so what the user approves
      is what actually runs - not a summary of it

R6 is the one that a naive implementation gets wrong in the dangerous direction: a plain
Event.wait(timeout=300) leaves the worker sitting in a modal nobody is looking at, and
the tool then executes when the answer finally arrives.
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import deskpilot as app
import web_main
from web_dialogs import DialogRouter

PASS = FAIL = 0
fails = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        fails.append(name)
        print("FAIL  %s   %s" % (name, str(detail)[:300]))


class Fake:
    """Just enough WebApp for _ask_permission_modal."""

    def __init__(self, win=True):
        self._win = object() if win else None
        self._closed = False
        self._stop_event = threading.Event()
        self._events = []
        self._dialogs = DialogRouter(push=lambda k, p: self._events.append((k, p)))
        self._chrome_dirty = False
        self._await_user = 0
        self._await_lock = threading.Lock()

    def _permission_preview(self, name, args):
        return "PREVIEW[%s] %s" % (name, sorted(args))

    # C12: the modal now brackets its wait with the awaiting-counter. DELEGATED to the real methods
    # rather than reimplemented here - a stub that copies the logic can drift from the code under test
    # and then certify an old shape. Only the two fields are faked.
    _await_user_begin = app.DeskpilotApp._await_user_begin
    _await_user_end = app.DeskpilotApp._await_user_end
    _awaiting_user = app.DeskpilotApp._awaiting_user
    _on_chat_state_change = web_main.WebApp._on_chat_state_change


# Call the WEB override, not the app's Tk original. My first version reached for
# app.DeskpilotApp._ask_permission_modal, which posts a real Tk dialog via self._post and
# died on AttributeError - so every check below failed, and the one that "passed"
# (R6's timing) passed only because the timestamps were never set. A control that passes
# because the measurement is missing is the trap this project keeps hitting.
MODAL = web_main.WebApp._ask_permission_modal


def run_modal(f, name="run_shell", args=None, answer=None, delay=0.15):
    """Call the modal on a worker thread; optionally answer it from 'the page'."""
    box = {}

    def worker():
        box["v"] = MODAL(f, name, args if args is not None else {"command": "echo hi"})

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    deadline = time.time() + 3
    while time.time() < deadline and not f._dialogs._pending:
        time.sleep(0.01)
    key = next(iter(f._dialogs._pending), None)
    if key is not None and answer is not None:
        time.sleep(delay)
        f._dialogs.answer(key, answer)
    th.join(timeout=8)
    return box.get("v", "NO-RETURN"), key


print("=== R1: no window means refuse, never assume ===")
f = Fake(win=False)
v, key = run_modal(f)
check("returns False with no window", v is False, repr(v))
check("and does not queue a dialog nobody would see", key is None, f._events)

print("\n=== R2: stopped/closed turn refuses without asking ===")
f = Fake()
f._stop_event.set()
v, key = run_modal(f)
check("returns False when the turn was stopped", v is False, repr(v))
check("no dialog was raised", key is None, f._events)
f = Fake()
f._closed = True
v, key = run_modal(f)
check("returns False when the app is closing", v is False, repr(v))

print("\n=== R3/R4: the user's answer is what decides ===")
f = Fake()
v, key = run_modal(f, answer=False)
check("answering No refuses", v is False, repr(v))
f = Fake()
v, key = run_modal(f, answer=True)
check("answering Yes allows", v is True, repr(v))

print("\n=== R5: an unanswered modal refuses ===")
f = Fake()
# Shrink the wait so this test is not five minutes long. The default is what matters:
# _ask's own default is 300 s and the caller passes no timeout, so an unanswered modal
# eventually refuses rather than granting.
orig = DialogRouter._ask


def short(self, kind, title, message, default=None, timeout=300.0, cancel=None):
    return orig(self, kind, title, message, default=default, timeout=0.4, cancel=cancel)


DialogRouter._ask = short
try:
    f = Fake()
    v, key = run_modal(f, answer=None)
    check("an unanswered modal returns False, not True", v is False, repr(v))
finally:
    DialogRouter._ask = orig

print("\n=== R6: Stop releases it promptly (the dangerous direction) ===")
f = Fake()
box = {}


def worker():
    box["t0"] = time.time()
    box["v"] = MODAL(f, "run_shell", {"command": "echo hi"})
    box["t1"] = time.time()


th = threading.Thread(target=worker, daemon=True)
th.start()
deadline = time.time() + 3
while time.time() < deadline and not f._dialogs._pending:
    time.sleep(0.01)
key = next(iter(f._dialogs._pending), None)
check("a dialog was raised", key is not None)
time.sleep(0.2)
f._stop_event.set()                     # user hits Stop while the modal is open
th.join(timeout=6)
ran = "t1" in box and "t0" in box
check("the worker actually completed (so the timing below is real)", ran,
      "worker never returned - a missing measurement must not read as a pass")
elapsed = box.get("t1", 0) - box.get("t0", 0)
check("Stop makes it refuse", box.get("v") is False, repr(box.get("v")))
check("and it returns promptly, not after the full timeout",
      ran and elapsed < 3.0, "%.2fs elapsed" % elapsed)

print("\n=== R7: the user sees the app's real preview ===")
f = Fake()
v, key = run_modal(f, answer=True)
pushed = [p for k, p in f._events if k == "dialog"]
check("a dialog event was pushed", bool(pushed), f._events)
if pushed:
    msg = pushed[0].get("message", "")
    check("the message is _permission_preview() output, not a re-summary",
          msg.startswith("PREVIEW[run_shell]"), msg[:120])
    check("the title names the tool", "run_shell" in pushed[0].get("title", ""),
          pushed[0])

print("\n=== controls ===")
_f0 = FAIL
check("(deliberate) this one MUST fail", False, "expected failure")
check("control: the harness recorded it", FAIL - _f0 == 1, FAIL - _f0)
FAIL -= 1
fails.remove("(deliberate) this one MUST fail")
# The sharpest control: an override that always returned True would satisfy R4 and break
# R3. Assert the two answers produced OPPOSITE results, which no constant can do.
always_true = lambda self, n, a: True
check("control: No and Yes produced opposite answers (so the answer is read, not fixed)",
      run_modal(Fake(), answer=False)[0] != run_modal(Fake(), answer=True)[0])
check("control: a stub that always allows WOULD pass R4 but fail R3",
      always_true(None, "x", {}) is True, "sanity: the stub itself works")

print("\n%d passed, %d failed" % (PASS, FAIL))
if fails:
    print("FAILURES: %s" % fails)
sys.exit(1 if FAIL else 0)
