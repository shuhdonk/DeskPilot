# -*- coding: utf-8 -*-
r"""v1.2.91: dialog chime, and the right-click menu must survive an auto-scrolling transcript.

Two owner requests, 2026-11-13:

1. "whenever you do a popup, like ask a question or plan approval/question whatever, can deskpilot
   make a faint notification sound so I will know if I have it miminized?"
   Hooked at _await_user_begin, which EVERY human-facing modal already funnels through - permission
   prompt, question, plan approval, MCP elicitation. Hooking each dialog separately would miss the
   next one anyone adds, which is precisely how the status pill and spell check ended up unwired.

2. "if the chat window is scrolling and I right click, when the chat window scrolls/moves it closes
   the right click menu, if it is still it stays open" (with a recording). My own bug from v1.2.89:
   I closed the menu on `scroll`, and the transcript auto-scrolls while a turn streams, so the menu
   dismissed itself a frame after opening. `scroll` also fires for programmatic scrollTop changes;
   `wheel` fires only on real user input, which is the case where a floating menu should go away.

⚠ The chime cannot be asserted by hearing it. What IS assertable, and what this suite pins: the
setting exists and defaults on, the hook is at the single funnel rather than per-dialog, it is SILENT
when the window is already foreground, and it can never raise - a machine with no audio endpoint or
a non-Windows import must not break the dialog that matters more than the beep.
"""
import io
import json
import os
import pathlib
import re
import sys
import tempfile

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


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")
DS = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")

print("=== 1. the chime is at the single modal funnel ===")
check("_notify_chime exists", "def _notify_chime" in DS)
funnel = DS[DS.find("    def _await_user_begin"):]
funnel = funnel[:funnel.find("\n    def ")]
check("_await_user_begin calls it", "_notify_chime()" in funnel, funnel[:300])
check("and OUTSIDE the await lock (a sound call must not hold it)",
      funnel.find("_notify_chime()") > funnel.find("self._await_user += 1")
      and "with self._await_lock" in funnel[:funnel.find("_notify_chime()")]
      and funnel.strip().endswith("_notify_chime()   # outside the lock: a sound call must not hold it")
      or "_notify_chime()" in funnel.split("self._on_chat_state_change()")[1],
      funnel[:400])

body = DS[DS.find("    def _notify_chime"):]
body = body[:body.find("\n    def ")]
check("it is gated on the setting", 'settings.get("notify_sound"' in body)
check("it checks the FOREGROUND PROCESS, not a focus flag",
      "GetWindowThreadProcessId" in body and "GetCurrentProcessId" in body)
check("it returns early when we are already foreground",
      re.search(r"if pid\.value == .*GetCurrentProcessId\(\):\s*\n\s*return", body) is not None)
check("it uses the QUIET system default, not a critical tone",
      "MB_OK" in body and "MB_ICONHAND" not in body.split("winsound.MessageBeep")[1][:80])
check("winsound is imported lazily inside the function",
      "import winsound" in body and "\nimport winsound" not in DS[:DS.find("def _notify_chime")])
check("every failure is swallowed", re.search(r"except Exception:\s*\n\s+pass", body) is not None)

print("\n=== 2. the setting exists, defaults on, and is in BOTH schema copies ===")
check("DEFAULT_SETTINGS has notify_sound True",
      re.search(r'"notify_sound": True,', DS) is not None)
copies = [HERE / "next" / "settings_schema.py",
          HERE.parent / "deskpilot_data" / "next" / "settings_schema.py"]
for p in copies:
    t = p.read_text(encoding="utf-8", errors="replace")
    check("schema field present in %s" % p.parent.parent.name,
          'key="notify_sound"' in t, p)
# apply_values must not drop an unlisted key - assert the field is a real field, not a stray dict.
for p in copies:
    t = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'dict\(key="notify_sound".{0,400}?\),', t, re.S)
    check("it is a well-formed bool field in %s" % p.parent.parent.name,
          m is not None and 'type="bool"' in m.group(0) and 'store="top"' in m.group(0),
          m.group(0)[:160] if m else None)

print("\n=== 3. behaviour: the chime never raises, whatever the machine lacks ===")
import deskpilot as app

tmp = pathlib.Path(tempfile.mkdtemp(prefix="chime_"))
app.SETTINGS_FILE = tmp / "s.json"
app.CHATS_FILE = tmp / "c.json"


class _Chime:
    def __init__(self, notify=True):
        self.settings = {"notify_sound": notify}
        self._await_lock = __import__("threading").Lock()
        self._await_user = 0
        self.chats = {"chats": {}, "order": []}
        self.current_chat_id = None

    def _on_chat_state_change(self):
        pass


c = _Chime()
try:
    app.DeskpilotApp._notify_chime(c)
    check("_notify_chime never raises on this machine", True)
except Exception as e:
    check("_notify_chime never raises on this machine", False, repr(e))

# Disabled setting must not even try.
calls = []
_real_beep = None
try:
    import winsound
    _real_beep = winsound.MessageBeep
    winsound.MessageBeep = lambda *a, **k: calls.append(a)
except Exception:
    check("winsound importable here (else the beep path is untestable)", False, "skipped")

off = _Chime(notify=False)
try:
    app.DeskpilotApp._notify_chime(off)
    check("notify_sound=False stays completely silent", not calls, calls)
except Exception as e:
    check("notify_sound=False stays completely silent", False, repr(e))

# Foreground: patch the Win32 probes so "our process is foreground" is simulated.
if _real_beep is not None:
    import ctypes

    def _write_pid(pidref, value):
        """Write through whatever the production code handed us.

        ⚠ It passes `ctypes.byref(pid)`, and a CArgObject has NO `.value` setter - the first
        version did `pidref.value = ...`, which raised AttributeError inside the fake, the real
        `except Exception: pass` swallowed it, and the "no beep when foreground" check PASSED FOR
        THE WRONG REASON while the "beeps otherwise" check failed. A function whose contract is
        "never raise" needs its positive path proven separately, or every failure in it looks like
        a correct early return.
        """
        obj = getattr(pidref, "_obj", pidref)
        obj.value = value
        return 0

    class _FakeUser32:
        def GetForegroundWindow(self):
            return 1234

        def GetWindowThreadProcessId(self, hwnd, pidref):
            return _write_pid(pidref, ctypes.windll.kernel32.GetCurrentProcessId())

    class _FakeKernel32:
        @staticmethod
        def GetCurrentProcessId():
            return ctypes.windll.kernel32.GetCurrentProcessId()

    real_user32, real_k32 = ctypes.windll.user32, ctypes.windll.kernel32
    ctypes.windll.user32 = _FakeUser32()
    ctypes.windll.kernel32 = _FakeKernel32()
    # Positive control: if the monkeypatch did not take, BOTH checks below pass/fail for reasons
    # unrelated to the code under test. Prove the seam is live before trusting either answer.
    check("the user32 monkeypatch is actually in effect",
          getattr(ctypes.windll, "user32", None).__class__.__name__ == "_FakeUser32",
          type(getattr(ctypes.windll, "user32", None)).__name__)
    try:
        calls.clear()
        app.DeskpilotApp._notify_chime(_Chime())
        check("no beep when our window is already foreground", not calls, calls)
    finally:
        ctypes.windll.user32, ctypes.windll.kernel32 = real_user32, real_k32

    class _FakeUser32B(_FakeUser32):
        def GetWindowThreadProcessId(self, hwnd, pidref):
            return _write_pid(pidref, 999999)   # some other process owns the foreground

    ctypes.windll.user32 = _FakeUser32B()
    try:
        calls.clear()
        app.DeskpilotApp._notify_chime(_Chime())
        check("beeps when another window is foreground", len(calls) == 1,
              "calls=%r (empty means the swallow hid a fake-harness error)" % (calls,))
    finally:
        ctypes.windll.user32 = real_user32
        winsound.MessageBeep = _real_beep

    # No foreground window at all (lock screen / no desktop) must stay silent, not raise.
    class _FakeUser32C:
        def GetForegroundWindow(self):
            return 0

        def GetWindowThreadProcessId(self, *a):
            raise AssertionError("must not be reached")

    ctypes.windll.user32 = _FakeUser32C()
    try:
        calls.clear()
        app.DeskpilotApp._notify_chime(_Chime())
        check("silent and safe with no foreground window", not calls, calls)
    finally:
        ctypes.windll.user32 = real_user32

# The funnel must still work when the chime is broken - a beep can never be allowed to strand a
# modal. ⚠ The stub is NOT a DeskpilotApp subclass, so patching the CLASS would leave the instance
# without the attribute at all (AttributeError, first version). Patch the instance.
def _boom(self):
    raise RuntimeError("boom")


# The contract is that a raising chime must NOT propagate: this call parks a worker behind a modal
# the user has to be able to answer, so the funnel wraps it rather than trusting the callee.
c2 = _Chime()
c2._notify_chime = _boom.__get__(c2, _Chime)
raised = None
try:
    app.DeskpilotApp._await_user_begin(c2)
except Exception as e:
    raised = e
check("a raising chime does not propagate out of _await_user_begin", raised is None, repr(raised))
check("and the await counter still incremented", c2._await_user == 1, c2._await_user)

import shutil
shutil.rmtree(tmp, ignore_errors=True)

print("\n=== 4. the right-click menu survives an auto-scroll ===")
check("it no longer closes on `scroll`",
      not re.search(r'addEventListener\("scroll",\s*hideMenu', UI), "scroll handler still present")
check("it closes on real user wheel input instead",
      re.search(r'addEventListener\("wheel",\s*hideMenu', UI) is not None)
check("Escape still closes it", re.search(r'e\.key === "Escape"', UI) is not None)
check("an outside pointerdown still closes it",
      re.search(r'addEventListener\("pointerdown",\s*\(e\) => \{ if \(!menu\.contains', UI) is not None)
check("the reason is recorded in the file", "auto-scrolls" in UI or "programmatic scrollTop" in UI)

if not re.search(r'id="ctxm"|MENU_ID = "ctxm"', UI):
    print("\nSKIP browser half - no menu in the markup")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "CHIME + MENU OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

import _browser as B

if not B.browser_available():
    print("\nSKIP browser half - no Chromium on this box")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "CHIME + MENU OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

print("\n=== 5. browser: programmatic scroll keeps the menu open (the reported bug) ===")
r = B.run_html(B.shell_doc(), """
  const ta = document.getElementById('text');
  ta.value = 'some text to act on'; ta.focus(); ta.setSelectionRange(0, 4);
  ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                  clientX: 60, clientY: 80}));
  const m = document.getElementById('ctxm');
  const opened = !m.classList.contains('hidden');
  // This is what a streaming turn does ~20x/sec: the transcript is scrolled programmatically.
  const tr = document.querySelector('.transcript');
  if (tr) { tr.scrollTop = (tr.scrollTop || 0) + 40; }
  document.dispatchEvent(new Event('scroll', {bubbles: true}));
  tr && tr.dispatchEvent(new Event('scroll', {bubbles: true}));
  const afterScroll = !m.classList.contains('hidden');
  // And a real user wheel gesture SHOULD still dismiss it.
  ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                  clientX: 60, clientY: 80}));
  const reopened = !m.classList.contains('hidden');
  window.dispatchEvent(new WheelEvent('wheel', {deltaY: 40, bubbles: true}));
  const afterWheel = !m.classList.contains('hidden');
  return {opened, afterScroll, reopened, afterWheel};
""")
check("the menu opens", r.get("opened") is True, r)
check("a programmatic/turn-driven scroll does NOT close it (the reported bug)",
      r.get("afterScroll") is True, r)
check("it can be reopened", r.get("reopened") is True, r)
check("a real wheel gesture DOES close it", r.get("afterWheel") is False, r)

print("\n=== 6. browser: Escape and outside click still close it ===")
r2 = B.run_html(B.shell_doc(), """
  const ta = document.getElementById('text');
  ta.value = 'x'; ta.focus(); ta.setSelectionRange(0, 1);
  const m = document.getElementById('ctxm');
  const open = () => ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true,
                        cancelable: true, clientX: 60, clientY: 80}));
  open();
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
  const afterEsc = !m.classList.contains('hidden');
  open();
  document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
  const afterClick = !m.classList.contains('hidden');
  return {afterEsc, afterClick};
""")
check("Escape closes it", r2.get("afterEsc") is False, r2)
check("an outside click closes it", r2.get("afterClick") is False, r2)

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "CHIME + MENU OK", ok, len(fail)))
for n in fail:
    print("  - %s" % n)
sys.exit(1 if fail else 0)
