# -*- coding: utf-8 -*-
r"""v1.2.89: right-click copy/paste menu, and questions that wait until you answer.

Two owner requests, 2026-11-13:

1. "when I am away from the computer and you ask me something, can it not end until i respond ...
   Rather it just stay up until I answer and then continue on."
   Measured cause: web_dialogs._ask() defaults to `timeout: float = 300.0` and askquestion() passed
   no timeout, so a question silently answered "NOT ANSWERED" five minutes after the owner stepped
   away. Fix: askquestion() passes timeout=None; _ask() treats None as "no deadline" and loops on
   the existing cancel predicate. ⚠ Permission prompts KEEP 300 s on purpose - they fail closed
   (default=False/None), and loosening a security gate is the owner's call, not an incidental one.

2. "can we add it so I you right click and bring up menu menu to copy paste cut etc? Right now you
   can't right click anywhere in the app."
   Measured cause: pywebview suppresses the browser context menu BY DESIGN (maintainer: "to hide
   browser UI attributes"). Not our bug, and enabling WebView2's native menu would expose Save as /
   View source / Print. Fix: a small in-page menu, per-target items only.

The browser half installs its OWN recording bridge stub instead of relying on _browser.py's, because
the harness has no paste_text - a test that silently no-ops when the bridge is absent would pass
without proving anything about Paste.
"""
import io
import os
import pathlib
import re
import sys
import threading
import time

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
        print("FAIL %s%s" % (name, ("  <- " + str(extra)[:220]) if extra else ""))


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")
WD = (HERE / "web_dialogs.py").read_text(encoding="utf-8", errors="replace")

print("=== 1. the question no longer expires ===")
check("_ask() accepts timeout=None",
      re.search(r"timeout:\s*Optional\[float\]\s*=\s*300\.0", WD) is not None)
check("the wait loop has a real no-deadline branch",
      re.search(r"deadline = None if timeout is None else time\.monotonic\(\) \+ timeout", WD)
      is not None)
check("and loops on `deadline is None or ...` (not a huge number pretending to be infinite)",
      re.search(r"while deadline is None or time\.monotonic\(\) < deadline:", WD) is not None)
q = re.search(r'v = self\._ask\("question".{0,260}?\)\n', WD, re.S)
check("askquestion() passes timeout=None", q is not None and "timeout=None" in q.group(0),
      q.group(0)[:200] if q else "call site not found")
check("it still passes cancel= (the only exit besides an answer)",
      q is not None and "cancel=cancel" in q.group(0))

print("\n=== 2. permission prompts still fail closed on timeout (deliberate) ===")
# Pinned so a later "make them all infinite" edit is a decision, not an accident.
perm = re.findall(r'self\._ask\("(okcancel|yesnocancel)".{0,200}?\)\n', WD, re.S)
check("permission-style dialogs found", bool(perm), perm)
check("none of them passes timeout=None",
      not any("timeout=None" in p for p in perm),
      "a permission prompt that waits forever changes a gate that fails closed")

print("\n=== 3. behaviour: an unanswered question does NOT time out ===")
# ⚠ Asserting "it waited 310 s" would prove nothing about an infinite wait and cost 5 minutes.
# Instead: drive _ask() with a short timeout to prove the deadline path still fires, then with
# timeout=None + a cancel that flips after a moment, proving the ONLY exit is cancel.
import web_dialogs as wdm

Dlg = None
for nm in dir(wdm):
    ob = getattr(wdm, nm)
    if isinstance(ob, type) and hasattr(ob, "askquestion") and hasattr(ob, "_ask"):
        Dlg = ob
        break
check("found the dialog class carrying askquestion/_ask", Dlg is not None, Dlg)

if Dlg is not None:
    # Construct for real. The first run of this suite used __new__ and hand-set _lock/_pending/
    # _answers/_push, which missed _ids and died on AttributeError inside _ask(). __init__ takes
    # only the push callable, so there is no reason to bypass it.
    d = Dlg(lambda *a, **k: None)

    # (a) the deadline path still works when a timeout IS given
    t0 = time.monotonic()
    got = d._ask("question", "t", "q?", default="D", timeout=0.4,
                 cancel=lambda: False)
    el = time.monotonic() - t0
    check("a finite timeout still expires and returns the default",
          got == "D" and 0.3 < el < 3.0, "got=%r elapsed=%.2fs" % (got, el))

    # (b) timeout=None waits past that same deadline, and exits only on cancel
    state = {"cancel": False}
    res = {}

    def worker():
        res["v"] = d._ask("question", "t", "q?", default="D", timeout=None,
                          cancel=lambda: state["cancel"])

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    time.sleep(1.2)                      # 3x the finite timeout above
    check("timeout=None is still waiting well past the old 0.4 s deadline",
          th.is_alive() and "v" not in res, res)
    state["cancel"] = True               # what Stop / window-close does
    th.join(timeout=3.0)
    check("cancel releases the wait promptly (no unkillable hang)",
          not th.is_alive(), res)
    check("and a cancelled wait returns the default, not a grant", res.get("v") == "D", res)

    # (c) an answer still resolves it immediately
    res2 = {}

    def worker2():
        res2["v"] = d._ask("question", "t", "q?", default="D", timeout=None,
                           cancel=lambda: False)

    th2 = threading.Thread(target=worker2, daemon=True)
    th2.start()
    time.sleep(0.3)
    key = next(iter(d._pending))
    d.answer(key, "my answer")          # the bridge's own entry point, not internals
    th2.join(timeout=3.0)
    check("answering resolves an indefinite wait at once",
          res2.get("v") == "my answer", res2)

print("\n=== 4. the right-click menu exists and is scoped per target ===")
check("a contextmenu handler is installed", "contextmenu" in UI)
check("it is the in-page menu, not the native one", 'MENU_ID = "ctxm"' in UI)
check("Cut / Copy / Paste / Select all are all offered",
      all(w in UI for w in ('"Cut"', '"Copy"', '"Paste"', '"Select all"')))
check("it stays inert where there is nothing to do (no empty menu)",
      re.search(r"return;\s+// nothing to do here", UI) is not None)
check("preventDefault only fires once it knows it is replacing the menu",
      UI.find("e.preventDefault();   // only once") > 0
      or re.search(r"e\.preventDefault\(\);\s*//\s*only once", UI) is not None)
# ⚠ A grep for a token that also appears in PROSE is worthless: the first version of this check
# asserted `"clipboard.readText" not in UI` and failed on the very comment explaining why we do
# not use it. So the source check strips comment lines, and the real proof is behavioural - the
# browser half poisons the clipboard read API and asserts it is never called.
CODE = "\n".join(l for l in UI.split("\n")
               if not l.strip().startswith(("//", "*", "/*")))
check("Paste goes through the bridge, not the web Clipboard read API",
      "a.paste_text()" in CODE and "readText(" not in CODE)
check("paste dispatches input so autosize and send-state update",
      re.search(r't\.dispatchEvent\(new Event\("input", \{ bubbles: true \}\)\)', UI) is not None)
check("it uses setRangeText (keeps native undo) rather than value splicing",
      "setRangeText(" in UI)
check("menu closes on Escape, outside pointerdown, wheel and blur",
      all(re.search(p, UI) for p in (
          r'e\.key === "Escape"', r"pointerdown.*hideMenu", r'wheel", hideMenu',
          r'blur", hideMenu')))

if not re.search(r"<textarea id=\"text\"", UI):
    print("\nSKIP browser half - composer markup not found")
else:
    import _browser as B
    if not B.browser_available():
        print("\nSKIP browser half - no Chromium on this box")
    else:
        # A recording stub installed BEFORE the page script runs, so Paste is provable.
        STUB = """
        window.__copied = [];
        window.__readCalls = 0;
        window.pywebview = {api: {
          copy_text: (t) => { window.__copied.push(String(t)); return {ok: true}; },
          paste_text: () => Promise.resolve({text: "PASTED-VIA-BRIDGE"}),
        }};
        // Poison the web Clipboard read API. If Paste ever routes through it instead of the
        // bridge, __readCalls goes up and the test fails - which a source grep cannot prove.
        try { Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {
          writeText: (t) => { window.__copied.push(String(t)); return Promise.resolve(); },
          readText: () => { window.__readCalls++; return Promise.resolve('POISON'); },
        }}); } catch (e) {}
        """
        print("\n=== 5. browser: the menu paints at the pointer and clamps to the viewport ===")
        r = B.run_html(B.shell_doc(), STUB + """
          const ta = document.getElementById('text');
          ta.value = 'hello world';
          ta.focus(); ta.setSelectionRange(0, 5);
          const ev = new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                    clientX: 40, clientY: 60});
          ta.dispatchEvent(ev);
          const m = document.getElementById('ctxm');
          const b = Array.from(m.querySelectorAll('button'));
          return {hidden: m.classList.contains('hidden'),
                  prevented: ev.defaultPrevented,
                  labels: b.map(x => x.textContent),
                  disabled: b.map(x => x.disabled),
                  left: m.style.left, top: m.style.top,
                  w: Math.round(m.getBoundingClientRect().width),
                  h: Math.round(m.getBoundingClientRect().height)};
        """)
        check("the menu is shown on right-click inside the composer",
              r.get("hidden") is False, repr(r))
        check("and it suppressed the native menu", r.get("prevented") is True, repr(r))
        check("composer items are Cut, Copy, Paste, Select all",
              r.get("labels") == ["Cut", "Copy", "Paste", "Select all"], r.get("labels"))
        check("with a selection, Cut and Copy are enabled",
              (r.get("disabled") or []) == [False, False, False, False], r.get("disabled"))

        print("\n=== 6. browser: no selection -> Cut/Copy disabled, not hidden ===")
        r2 = B.run_html(B.shell_doc(), STUB + """
          const ta = document.getElementById('text');
          ta.value = 'hello world';
          ta.focus(); ta.setSelectionRange(3, 3);
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                          clientX: 40, clientY: 60}));
          const m = document.getElementById('ctxm');
          const b = Array.from(m.querySelectorAll('button'));
          return {labels: b.map(x => x.textContent), disabled: b.map(x => x.disabled)};
        """)
        check("all four items still appear (stable menu, no jumping layout)",
              r2.get("labels") == ["Cut", "Copy", "Paste", "Select all"], r2.get("labels"))
        check("Cut and Copy are disabled with nothing selected",
              (r2.get("disabled") or [])[:2] == [True, True], r2.get("disabled"))

        print("\n=== 7. browser: empty composer offers only Paste ===")
        r3 = B.run_html(B.shell_doc(), STUB + """
          const ta = document.getElementById('text');
          ta.value = '';
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                          clientX: 40, clientY: 60}));
          const m = document.getElementById('ctxm');
          return {labels: Array.from(m.querySelectorAll('button')).map(x => x.textContent)};
        """)
        check("an empty box offers just Paste", r3.get("labels") == ["Paste"], r3)

        print("\n=== 8. browser: right-click on chrome shows NOTHING ===")
        r4 = B.run_html(B.shell_doc(), STUB + """
          const el = document.querySelector('.metrics') || document.body;
          const ev = new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                    clientX: 200, clientY: 20});
          el.dispatchEvent(ev);
          const m = document.getElementById('ctxm');
          return {hidden: m.classList.contains('hidden'), prevented: ev.defaultPrevented};
        """)
        check("no menu over chrome", r4.get("hidden") is True, repr(r4))
        check("and the native menu was NOT suppressed there (stays inert)",
              r4.get("prevented") is False, repr(r4))

        print("\n=== 9. browser: clamped inside the viewport near the right/bottom edge ===")
        r5 = B.run_html(B.shell_doc(), STUB + """
          const ta = document.getElementById('text');
          ta.value = 'x'; ta.focus(); ta.setSelectionRange(0, 1);
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
            clientX: window.innerWidth - 4, clientY: window.innerHeight - 4}));
          const m = document.getElementById('ctxm');
          const b = m.getBoundingClientRect();
          return {right: Math.round(b.right), bottom: Math.round(b.bottom),
                  iw: window.innerWidth, ih: window.innerHeight,
                  left: Math.round(b.left), top: Math.round(b.top)};
        """)
        check("menu stays inside the right edge",
              (r5.get("right") or 1e9) <= (r5.get("iw") or 0) - 7, repr(r5))
        check("and inside the bottom edge",
              (r5.get("bottom") or 1e9) <= (r5.get("ih") or 0) - 7, repr(r5))
        check("and never off-screen at the top/left",
              (r5.get("left") or -1) >= 0 and (r5.get("top") or -1) >= 0, repr(r5))

        print("\n=== 10. browser: Paste actually writes through the bridge ===")
        # ⚠ _browser._WRITER wraps the assert body in a NON-async `(function(){...})()`, so a
        # top-level `await` here is a SyntaxError that fails the whole page, not just this check.
        # The harness DOES resolve a returned Promise, so return one instead of awaiting.
        r6 = B.run_html(B.shell_doc(), STUB + """
          const ta = document.getElementById('text');
          ta.value = 'keep-'; ta.focus(); ta.setSelectionRange(5, 5);
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                          clientX: 40, clientY: 60}));
          const m = document.getElementById('ctxm');
          const btn = Array.from(m.querySelectorAll('button'))
                           .find(x => x.textContent === 'Paste');
          btn.click();
          return new Promise((resolve) => setTimeout(() => resolve({
            value: ta.value, hidden: m.classList.contains('hidden'),
            reads: window.__readCalls,
            poisoned: /__readCalls/.test(String(navigator.clipboard.readText))
          }), 250));   // the bridge call is async
        """)
        check("Paste inserted the bridge's clipboard text",
              (r6.get("value") or "") == "keep-PASTED-VIA-BRIDGE", repr(r6))
        check("the clipboard read API really was poisoned (else the next check is vacuous)",
              r6.get("poisoned") is True, repr(r6))
        check("and Paste never touched it - it used the bridge",
              r6.get("reads") == 0, repr(r6))
        check("and the menu closed after the action", r6.get("hidden") is True, repr(r6))

        print("\n=== 11. browser: Copy uses the bridge; Escape closes ===")
        r7 = B.run_html(B.shell_doc(), STUB + """
          const ta = document.getElementById('text');
          ta.value = 'copy me please'; ta.focus(); ta.setSelectionRange(0, 7);
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                          clientX: 40, clientY: 60}));
          const m = document.getElementById('ctxm');
          Array.from(m.querySelectorAll('button')).find(x => x.textContent === 'Copy').click();
          const afterCopy = {copied: window.__copied.slice(),
                             hidden: m.classList.contains('hidden')};
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                          clientX: 40, clientY: 60}));
          const openAgain = !m.classList.contains('hidden');
          document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
          return {...afterCopy, openAgain,
                  hiddenAfterEsc: m.classList.contains('hidden')};
        """)
        check("Copy sent the selection to the bridge clipboard",
              (r7.get("copied") or []) == ["copy me"], repr(r7))
        check("the menu closed after the action", r7.get("hidden") is True, repr(r7))
        check("Escape closes an open menu",
              r7.get("openAgain") is True and r7.get("hiddenAfterEsc") is True, repr(r7))

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "CTX MENU + ASK OK", ok, len(fail)))
for n in fail:
    print("  - %s" % n)
sys.exit(1 if fail else 0)
