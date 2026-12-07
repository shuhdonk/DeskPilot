# -*- coding: utf-8 -*-
r"""Headless integration test for the web shell: does WebApp actually come up?

WHY THIS IS THE TEST THAT MATTERS. Every earlier test here checked one piece in
isolation. The thing that would actually break the app is the SEAM: _init_ui() replacing
Tk's, and the 120-odd existing call sites then hitting a shim that does not exist. Those
failures do not surface at startup - they surface inside a queued callback on the pump
thread, where _poll_ui_queue catches the exception, prints a traceback to a console
nobody is watching, and carries on. The UI would look alive and be quietly wrong.

So this constructs the real WebApp with no window and no webview, and drives the real
methods.

PROTECTING THE USER'S DATA AND PROCESSES (both are load-bearing, not hygiene):
  - SETTINGS_FILE / CHATS_FILE are repointed at a temp dir BEFORE construction, so a
    test never reads or writes the live 66-chat store.
  - _mcp_connect_all is stubbed. Left real it would spawn the configured MCP servers -
    node/npx children - from a test, which is exactly the kind of side effect that
    poisons the single-slot local engine and the user's running app.
  - _refresh_ctx_topbar is stubbed so nothing probes the inference server.
"""
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app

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
        print("FAIL  %s   %s" % (name, str(detail)[:400]))


# ── isolate the store BEFORE anything reads it ─────────────────────────────
tmp = Path(tempfile.mkdtemp(prefix="webshell_"))
store = tmp / "deskpilot_settings.json"
chats = tmp / "deskpilot_chats.json"
# Seed from DEFAULT_SETTINGS, not from a hand-written dict. My first attempt typed
# tool_permissions as "ask" when the app stores a {tool: level} DICT there, and
# load_settings() died on .setdefault() - a crash in the app that was really a wrong
# fixture, and the kind of thing that makes you "fix" correct code.
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1",
             "model_name": "test-model", "api_key": "",
             "window_geometry": "1280x800+100+100"})
store.write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = store
app.CHATS_FILE = chats
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"

# No network, no MCP children.
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                                   # noqa: E402
from transcript_buffer import TranscriptBuffer                    # noqa: E402

# Stub the two startup side effects (asserted later, so a stub cannot hide a bug).
spawned = {"mcp": 0, "ctx": 0}
web_main.WebApp._mcp_connect_all = lambda self: spawned.__setitem__("mcp",
                                                                   spawned["mcp"] + 1)
web_main.WebApp._refresh_ctx_topbar = lambda self: spawned.__setitem__(
    "ctx", spawned["ctx"] + 1)

print("=== 1. construction: does _init_ui() complete with no Tk and no window? ===")
try:
    w = web_main.WebApp()
    built = True
except Exception as e:
    import traceback
    traceback.print_exc()
    built = False
    w = None
check("WebApp() constructed headlessly", built)

if w is not None:
    check("_mcp_connect_all was called (startup parity with Tk)", spawned["mcp"] == 1,
          spawned["mcp"])
    check("_refresh_ctx_topbar was called", spawned["ctx"] == 1, spawned["ctx"])
    check("a chat exists (new_chat ran, as Tk's _init_ui does)",
          len(w.chats["order"]) >= 1, w.chats["order"])
    check("welcome screen rendered into the buffer",
          len(w.chat_text.content()) > 20, repr(w.chat_text.content()[:80]))
    check("the pump thread is registered as the UI thread",
          app._ui_thread() is w._pump, app._ui_thread())
    check("the pump is alive", w._pump.is_alive())
    check("messagebox is routed away from Tk",
          getattr(app.messagebox, "_pending", None) is not None
          or hasattr(app.messagebox, "askyesno"), type(app.messagebox).__name__)
    check("simpledialog is routed too", hasattr(app.simpledialog, "askstring"))

    # ── 2. every widget name the app might touch exists ───────────────────
    print("\n=== 2. the shim surface is complete ===")
    import ast
    src = Path(HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(src)
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef) and n.name == "DeskpilotApp")
    import re
    assigned = set()
    for m in cls.body:
        if isinstance(m, ast.FunctionDef):
            body = ast.get_source_segment(src, m) or ""
            for a in re.finditer(r"self\.(\w+)\s*=\s*(?:tk|ttk)\.(\w+)\(", body):
                assigned.add(a.group(1))
    missing = sorted(n for n in assigned if not hasattr(w, n))
    check("every Tk widget name has a web equivalent (%d names)" % len(assigned),
          not missing, "missing: %s" % missing)
    print("      names covered: %s" % sorted(assigned))

    # ── 3. the render path, end to end ────────────────────────────────────
    print("\n=== 3. render path: markdown in, HTML out ===")
    md = ("# Heading\n\nA **bold** word and `code`.\n\n"
          "- one\n- two\n\n```python\nx = 1\n```\n\n"
          "| a | b |\n|---|---|\n| 1 | 2 |\n")

    def feed():
        st = app.MarkdownStream(w)
        w._active_md = st
        st.feed(md)
        st.finish()
        w._active_md = None
    w._post(feed)
    deadline = time.time() + 5
    while time.time() < deadline and "Heading" not in w.chat_text.content():
        time.sleep(0.02)
    got = w.chat_text.content()
    check("the real MarkdownStream rendered into the buffer", "Heading" in got,
          repr(got[:160]))
    check("inline emphasis kept its tags", "bold" in str(w.chat_text.runs()),
          str(w.chat_text.runs())[:200])

    html = w._html.render(w.chat_text)
    # Match the OPENING TAG, not the literal "<h1>": _wrap_block adds class and
    # data-hook attributes, so an exact-string assertion fails on correct output. The
    # intent is "a heading element was emitted", which this tests just as well.
    check("HTML was produced", re.search(r"<h1[ >]", html) is not None, html[:200])
    # Same rule as the <h1> check above: match the OPENING TAG, not the exact string. Inline spans now
    # carry their Tk tag name as a class (`.bold`, `.italic`, `.strike`, `.inline_code`) so the
    # generated stylesheet can reach them - the colour of an inline code span depends on that - so a
    # literal "<strong>bold</strong>" assertion fails on correct output.
    check("bold became <strong>", re.search(r'<strong[^>]*>bold</strong>', html) is not None,
          html[:400])
    check("inline code carries its tag class", re.search(r'<code[^>]*class="inline_code"', html)
          is not None, html[:400])
    check("the code block became <pre>", re.search(r'<pre class="code_block"[ >]', html) is not None,
          html[:400])
    check("the table became a pre.mdtable", 'pre class="mdtable"' in html, html[-300:])
    check("HTML is non-empty and escaped", "<script" not in html.lower())

    # ── 4. chrome state ───────────────────────────────────────────────────
    print("\n=== 4. chrome state is JSON and reads real attributes ===")
    st = w._chrome_state()
    why = ""
    try:
        json.dumps(st)
        ok = True
    except Exception as exc:
        ok = False
        why = "%s: %s" % (type(exc).__name__, exc)
    check("chrome is JSON-serialisable", ok, why)
    for k in ("chats", "current", "busy", "model", "thinking", "ctx_pct", "version"):
        check("chrome has %s" % k, k in st, sorted(st))
    check("chrome reports the model from settings", st.get("model") == "test-model",
          st.get("model"))
    check("chrome lists the chat", len(st.get("chats", [])) >= 1, st.get("chats"))

    # ── 5. the bridge ─────────────────────────────────────────────────────
    print("\n=== 5. the JS bridge round-trips ===")
    api = web_main.Api(w)
    r = api.boot()
    check("boot() returned chrome+css+html",
          isinstance(r, dict) and "chrome" in r and "css" in r and "html" in r,
          str(r)[:300])
    check("boot() carried no error", not (isinstance(r, dict) and r.get("error")),
          str(r)[:400])
    check("css came from the app's tag table", ".bold" in r.get("css", ""),
          r.get("css", "")[:200])

    r = api.state()
    check("state() works", isinstance(r, dict) and "chats" in r, str(r)[:200])

    # send() must NOT hit the network: no client, so the worker will fail fast. What we
    # are testing is that the input path and the busy flag work, not that the model
    # answers.
    w.settings["server_url"] = "http://127.0.0.1:9/v1"
    r = api.send("hello there")
    check("send() returned chrome (not an error)",
          isinstance(r, dict) and "chats" in r and not r.get("error"), str(r)[:300])
    check("send() cleared the input buffer", w.input_text.content() == "",
          repr(w.input_text.content()))
    check("send() marked the turn busy", bool(w._busy) or w._closed, w._busy)
    # Let the doomed worker finish. It takes ~8 s, not milliseconds: the openai SDK
    # retries a connection error before giving up. Measured, not assumed
    # (dev_scripts/_busy.py dumped the thread stacks). A shorter wait here produced a
    # false FAIL that looked like a shell bug.
    for _ in range(600):
        if not w._busy:
            break
        time.sleep(0.05)
    check("the worker thread exited (busy cleared)", not w._busy, w._busy)
    err = w.chat_text.content()
    check("the failure was RENDERED, not swallowed",
          ("error" in err.lower() or "connection" in err.lower()
           or "refused" in err.lower() or "unreachable" in err.lower()),
          repr(err[-300:]))

    # ── 6. dialogs ────────────────────────────────────────────────────────
    print("\n=== 6. dialogs route to the page and answer back ===")
    box = {}

    def ask():
        box["v"] = app.messagebox.askyesno("Confirm", "Delete it?")
    th = threading.Thread(target=ask, daemon=True)
    th.start()
    deadline = time.time() + 3
    while time.time() < deadline and not w._dialogs._pending:
        time.sleep(0.02)
    check("askyesno pushed a dialog event", bool(w._dialogs._pending),
          w._dialogs._pending)
    key = next(iter(w._dialogs._pending), None)
    if key:
        w._dialogs.answer(key, True)
    th.join(timeout=3)
    check("askyesno returned the page's answer", box.get("v") is True, box)

    app.messagebox.showerror("Boom", "it broke")
    check("showerror queued a toast",
          any(t.get("level") == "error" for t in w._toasts), w._toasts)

    # ── 7. clipboard is real ──────────────────────────────────────────────
    print("\n=== 7. clipboard is not a no-op ===")
    # Save first: this runs on the user's machine and would otherwise destroy whatever
    # they had copied.
    from web_dialogs import _win_clipboard_get as _cg
    saved = _cg()
    w.root.clipboard_clear()
    w.root.clipboard_append("clip-me")
    back = w.root.clipboard_get()
    check("clipboard round-trips through Win32", "clip-me" in (back or ""), repr(back))
    if saved:
        w.root.clipboard_clear()
        w.root.clipboard_append(saved)
    else:
        w.root.clipboard_clear()

    # ── 7b. the pump drains, and does not recurse into itself ─────────────
    print("\n=== 7b. pump: drains, and is not re-entrant ===")
    # In the web build root.after() hands the callback to _ui_queue, so the pump's own
    # reschedule at the bottom of _poll_ui_queue used to re-enter the function and add a
    # stack frame every 50 ms, until RecursionError fired inside queue.get_nowait().
    # Both directions must hold: the guard stops the recursion, and it does NOT starve
    # the queue - a guard that swallowed callbacks would be worse than the crash.
    drained = []
    for i in range(25):
        w._post(lambda n=i: drained.append(n))
    deadline = time.time() + 3
    while time.time() < deadline and len(drained) < 25:
        time.sleep(0.02)
    check("queued callbacks still drain (%d/25)" % len(drained), len(drained) == 25,
          drained)
    check("and in order", drained == list(range(25)), drained)

    # A re-entrant call from inside a drained callback must be a no-op, not a nested drain.
    seen = {"ran": False, "nested": None}

    def outer():
        seen["ran"] = True
        # qsize(), not ._queue: the first version reached for a private attribute that does not
        # exist on queue.Queue, so outer() raised AttributeError, `nested` stayed None, and the
        # check below reported "drained NOTHING" as a number that was really an absence.
        # The decoy is what makes this check mean something. With an empty queue a nested drain
        # would also take 0 items, so the assertion passed with the guard DISABLED - a vacuous
        # check, caught by running c82. Queue an item first: guard on -> it is still there after
        # the re-entrant call; guard off -> the nested drain takes it.
        w._post(lambda: None)
        before = w._ui_queue.qsize()
        w._poll_ui_queue()                      # the exact shape the timer used to produce
        seen["nested"] = before - w._ui_queue.qsize()

    w._ui_queue.put(lambda: w._post(outer))
    deadline = time.time() + 3
    # Wait on `nested`, not `ran`: ran is set BEFORE the measurement, so polling it could read the
    # dict mid-callback and see None.
    while time.time() < deadline and seen["nested"] is None:
        time.sleep(0.02)
    check("a callback that re-enters the pump is handled", seen["ran"] is True, seen)
    check("the re-entrant call drained NOTHING (guard active)", seen["nested"] == 0,
          "nested drain took %s item(s); None means outer() never finished" % seen["nested"])

    # And the pump keeps running afterwards - the guard must reset, not latch.
    after = []
    w._post(lambda: after.append(1))
    deadline = time.time() + 3
    while time.time() < deadline and not after:
        time.sleep(0.02)
    check("the pump still runs after a guarded re-entry", bool(after),
          "the flag latched True and the UI would freeze")

    # The bug itself, measured: stack depth across several self-reschedule cycles. Before
    # the fix this climbed ~1 frame per 50 ms; flat now.
    depths = []

    def beat():
        d, f = 0, sys._getframe()
        while f is not None:
            d += 1
            f = f.f_back
        depths.append(d)
        w.root.after(1, beat)

    w.root.after(1, beat)
    time.sleep(0.6)
    check("stack depth does not grow as the pump reschedules (%d samples)" % len(depths),
          len(depths) >= 3 and (max(depths) - min(depths)) <= 6,
          "depths %s..%s over %d beats - growth means the pump is recursing"
          % (min(depths) if depths else None, max(depths) if depths else None, len(depths)))

    # ── 8. shutdown ───────────────────────────────────────────────────────
    print("\n=== 8. close is clean ===")
    pump = w._pump
    w.on_close()
    time.sleep(0.4)
    check("pump thread stopped", not pump.is_alive())
    check("_closed set", bool(w._closed))
    check("settings survived on disk", store.exists() and
          "window_geometry" in store.read_text(encoding="utf-8"),
          store.read_text(encoding="utf-8")[:120])

# ── 9. control: this suite can fail ────────────────────────────────────────
print("\n=== 9. control ===")
# This harness's check() is (name, cond, detail) - a boolean assert, not a value
# comparison. The first version passed four positional args and raised TypeError, which
# is at least a loud way to discover the harness was never exercised.
_f0 = FAIL
check("(deliberate) this one MUST fail", False, "expected failure")
check("control: the harness recorded it", FAIL - _f0 == 1, "FAIL moved by %d" % (FAIL - _f0))
FAIL -= 1
if "(deliberate) this one MUST fail" in fails:
    fails.remove("(deliberate) this one MUST fail")

print("\n=== SUMMARY ===")
print("%d passed, %d failed" % (PASS, FAIL))
if fails:
    print("FAILURES: %s" % fails)
sys.exit(1 if FAIL else 0)
