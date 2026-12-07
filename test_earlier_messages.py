# -*- coding: utf-8 -*-
r"""v1.2.96: 'Load earlier messages' must exist in the WEB build, not just in Tk.

The defect
----------
A chat longer than chat_render_window (default 120 entries) renders only its recent tail.
_render_chat_messages then calls _render_earlier_button to put the way back at the top.
That method built a real tk.Button(self.chat_text, ...).

In the web shell self.chat_text is a TranscriptBuffer, NOT a Tk widget, so tk.Button()
raises AttributeError: 'TranscriptBuffer' object has no attribute 'tk'. The whole body sat
inside a bare `except Exception: pass`, so nothing surfaced - and chat history past the
window became UNREACHABLE: still stored, still sent to the model, no control to view it.
web_ui.html had zero data-embed handlers either, so even a working button would have been
inert there.

Found while staging v1.2.95 for release, by rendering a real 300-message chat through the
real WebApp and counting what came out: 120 visible, no control, no route back.

The fix
-------
Two sinks, one behaviour. Tk keeps its embedded button. The non-Tk sink gets the line
emitted as text tagged ("note", EARLIER_TAG) with EARLIER_TAG bound to <Button-1> - the
same mechanism accordion headers already use, so the renderer adds data-hook and the page
forwards it to Api.hook(), which runs this app's own handler. No bridge method, no page
JS, no renderer table changed.

Why the assertions are shaped this way
--------------------------------------
* Driven through the REAL WebApp and a REAL chat store, not a hand-built buffer: the bug
  lived in the interaction between the window calculation and the sink, and a fixture that
  hand-inserts the control could not see it.
* The click is dispatched the way Api.hook dispatches it (read the binding back off the
  buffer, call it) rather than calling the lambda directly, so a broken tag_bind or a tag
  name typo fails here instead of in the app.
* Both sinks are asserted, because "fixed one sink, missed the other" is a failure class
  this project already has a suite about (drawer colours fixed live, vanished on replay).
* The CSS is checked on COMPUTED STYLE in a real browser. The control's colour comes from
  web_ui.html, not from tag_configure - stylesheet() ships only the boot tag table and
  this tag is minted per render - so a rule that does not apply is exactly the silent
  defect the visual-verification notes warn about.
"""
import io
import json
import pathlib
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:220]))
    ok += bool(cond)
    fail += (not cond)


import importlib.util

spec = importlib.util.spec_from_file_location("web_main_eb", HERE / "web_main.py")
wm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wm)
app = wm.app
from transcript_html import HtmlRenderer

N = 300
WINDOW = 120


def build_app():
    """A real WebApp on a real (temporary) profile, with a chat longer than the window."""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="eb_"))
    app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
    app.CHATS_FILE = tmp / "deskpilot_chats.json"
    app.DATA_DIR = tmp
    app.GEN_DIR = tmp / "generated_images"
    msgs = [{"role": "user" if i % 2 == 0 else "assistant",
             "content": ("QUESTION-%03d" if i % 2 == 0 else "ANSWER-%03d") % i,
             "ts": 1700000000 + i} for i in range(N)]
    app.CHATS_FILE.write_text(json.dumps(
        {"order": ["c1"], "chats": {"c1": {"title": "Long", "messages": msgs,
                                           "project": "", "created": 1700000000}}}),
        encoding="utf-8")
    s = app.load_settings()
    s["server_url"] = "http://127.0.0.1:1/v1"
    s["custom_system_prompt_enabled"] = False
    s["chat_render_window"] = WINDOW
    app.save_settings(s)
    w = wm.WebApp.__new__(wm.WebApp)
    w._init_state()
    # _init_ui starts the pump thread; _pump_stop is normally set earlier in __init__, so
    # a bare __new__ construction leaves the pump raising in its own thread. Harmless but
    # it litters the suite output with a traceback that is NOT the thing under test.
    import threading
    w._pump_stop = threading.Event()
    w._win = None          # _push_view bails out on this; without it the pump floods stderr
    w._init_ui()
    return w


def visible_users(html):
    return sum(1 for i in range(0, N, 2) if "QUESTION-%03d" % i in html)


def render(w):
    return w._html.render(w.chat_text)


# ── 1. the shipped path: control exists, and it is the app's own handler ─────
print("=== 1. web build: the control is rendered and wired ===")
w = build_app()
w.load_chat("c1", force=True)
h = render(w)

check("a long chat is windowed, not fully rendered",
      0 < visible_users(h) < N // 2, "%d of %d" % (visible_users(h), N // 2))
check("the render window is the configured one",
      visible_users(h) * 2 == WINDOW, "%d entries visible" % (visible_users(h) * 2))
check("the control is present", "Load earlier messages" in h)
check('it carries the renderer\'s data-hook', 'data-hook="load_earlier"' in h)
check("it is emitted as a real block element, not an unknown inline tag",
      '<div class="note clickable" data-hook="load_earlier">' in h,
      [ln for ln in h.split("<div") if "Load earlier" in ln][:1])
check("it reports how many messages are hidden",
      "%d earlier not shown" % (N - WINDOW) in h)
check("the hidden count is right",
      ("Load earlier messages (%d earlier not shown)" % (N - WINDOW)) in h)

# Api.hook's exact dispatch: read the binding back off the buffer, then call it.
fn = w.chat_text.tag_bind(app.DeskpilotApp.EARLIER_TAG, "<Button-1>")
check("the tag's <Button-1> handler is retrievable the way Api.hook reads it",
      callable(fn), repr(fn)[:120])

# ── 2. clicking it actually reveals the hidden history ──────────────────────
print("\n=== 2. dispatching the click reveals more history ===")
seen = []
before = visible_users(h)
for step in range(6):
    fn = w.chat_text.tag_bind(app.DeskpilotApp.EARLIER_TAG, "<Button-1>")
    if fn is None:
        break
    fn(None)                                  # what Api.hook does
    h = render(w)
    now = visible_users(h)
    seen.append(now)
    if now >= N // 2:
        break

check("the first click widens the view", seen and seen[0] > before,
      "%d -> %s" % (before, seen))
check("every click keeps widening until nothing is hidden",
      all(b > a for a, b in zip([before] + seen[:-1], seen)), seen)
check("repeated clicks eventually show the whole chat",
      visible_users(h) == N // 2, "%d of %d" % (visible_users(h), N // 2))
check("once nothing is hidden the control is gone",
      "Load earlier messages" not in h)
check("the oldest message is now on screen", "QUESTION-000" in h)
check("the newest is still on screen", "QUESTION-%03d" % (N - 2) in h)

# ── 3. the failure mode this replaces ───────────────────────────────────────
print("\n=== 3. the old swallow is gone: no silent no-op ===")
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
i = src.find("def _render_earlier_button")
body = src[i:src.find("\n    def ", i + 10)]
check("the method has a non-Tk branch", "TranscriptBuffer" in body or "note" in body)
check("the fallback binds the tag it emits",
      'tag_bind(self.EARLIER_TAG, "<Button-1>"' in body)
check("the emitted tag and the bound tag are the SAME tag",
      'insert("end", label, ("note", self.EARLIER_TAG))' in body)
check("the Tk path is untouched (still an embedded window)",
      "window_create" in body and "tk.Button" in body)
check("nothing in the web shell still expects the dead embed button",
      "data-embed" not in (HERE / "web_ui.html").read_text(encoding="utf-8"))

# ── 4. the Tk sink still gets its real button (parity) ──────────────────────
print("\n=== 4. Tk sink unchanged: still a real button, no stray line ===")
try:
    import tkinter as tk
except ImportError:
    tk = None
    print("  *** SKIP: no tkinter ***")

if tk is not None:
    root = tk.Tk()
    root.withdraw()
    txt = tk.Text(root)

    class TkSink:
        """Just enough of the app for the Tk branch, mirroring test_renderer_parity."""
        chat_text = txt
        _code_buttons = []
        calls = 0

        def _load_earlier_messages(self):
            self.calls += 1

    t = TkSink()
    t._code_buttons = []
    app.DeskpilotApp._render_earlier_button(t, 40)
    kids = txt.winfo_children()
    check("Tk got a real Button", any(isinstance(c, tk.Button) for c in kids), kids)
    # window_cget is NOT asserted: window_create places the window at the index given, and
    # asking for it back at "end-1c" raises TclError once the text after it changes. The
    # child widget existing inside the Text IS the embedded-window evidence.
    check("the button is embedded in the Text, not packed beside it",
          kids and kids[0].master is txt, [c.master for c in kids])
    check("the button keeps its label",
          any("\u2191 Load earlier messages (40 earlier not shown)" == c.cget("text")
              for c in txt.winfo_children() if isinstance(c, tk.Button)),
          [c.cget("text") for c in kids if isinstance(c, tk.Button)])
    check("the button is retained against GC", len(t._code_buttons) == 1,
          len(t._code_buttons))
    check("the Tk sink did NOT also get the fallback line",
          "Load earlier" not in txt.get("1.0", "end"), repr(txt.get("1.0", "end"))[:120])
    # clicking the Tk button must reach the same handler
    btn = next(c for c in txt.winfo_children() if isinstance(c, tk.Button))
    btn.invoke()
    check("the Tk button invokes the same handler", t.calls == 1, t.calls)
    root.destroy()

# ── 5. the browser half: does it LOOK like a control ────────────────────────
print("\n=== 5. browser: computed style + the click really calls the bridge ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the visual result is UNVERIFIED. ***")
else:
    w2 = build_app()
    w2.load_chat("c1", force=True)
    body = render(w2)
    css = HtmlRenderer(w2.chat_text.tag_map()).stylesheet()
    doc = B.shell_doc(chrome={"chats": [{"id": "c1", "title": "Long", "msgs": N,
                                         "project": "", "running": False, "selected": True}],
                              "current": "c1", "id": "c1", "title": "Long", "msgs": N,
                              "busy": False, "html": body},
                      transcript=body, css=css)
    r = B.run_html(doc, r"""
      const out = {};
      const el = document.querySelector('[data-hook="load_earlier"]');
      out.found = !!el;
      if (!el) return out;
      const cs = getComputedStyle(el);
      out.cursor = cs.cursor;
      out.bg = cs.backgroundColor;
      out.color = cs.color;
      out.border = cs.borderTopWidth + ' ' + cs.borderTopStyle;
      out.radius = cs.borderTopLeftRadius;
      out.text = el.textContent.trim();
      const box = el.getBoundingClientRect();
      out.w = Math.round(box.width); out.h = Math.round(box.height);
      out.visible = box.width > 40 && box.height > 8;
      const page = getComputedStyle(document.body).backgroundColor;
      out.differsFromPage = cs.backgroundColor !== page;
      window.__calls = [];
      el.click();
      out.calls = window.__calls.map(c => [c[0], c[1]]);
      return out;
    """)
    check("the control renders in the page", r.get("found"), r)
    check("it has a pointer cursor", r.get("cursor") == "pointer", r.get("cursor"))
    check("it is painted as a box, not bare text",
          r.get("visible") and r.get("border", "").startswith("1px"),
          {k: r.get(k) for k in ("w", "h", "border", "visible")})
    check("its background differs from the page background",
          r.get("differsFromPage"), r.get("bg"))
    check("its text is legible (not the page colour)",
          r.get("color") and r.get("color") != "rgb(232, 235, 242)", r.get("color"))
    check("clicking it calls Api.hook with the tag the renderer emitted",
          r.get("calls") == [["hook", ["load_earlier"]]], r.get("calls"))
    check("the label survived HTML escaping",
          "Load earlier messages" in (r.get("text") or ""), r.get("text"))

print("\nEARLIER MESSAGES OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
