# -*- coding: utf-8 -*-
"""The REPLAY path must colour drawer headers too - the path the owner's screenshot came from.

Why this exists as its own suite instead of more checks in test_colour_coding.py: that suite drives
the LIVE streaming path (_ui_tool_call_accordion / _ui_tool_output_accordion), while opening a saved
chat goes through _render_chat_messages, a different entry point into the same renderer. The
white-header bug of 2026-11-10 lived in the renderer, so it hit both - but nothing proved the second
path, and the owner's report was a chat loaded from the store.

The app is CONSTRUCTED FOR REAL here (temp SETTINGS_FILE / CHATS_FILE, the pattern test_web_shell.py
uses), not via __new__ + hand-set attributes. The first attempt did that and died on a missing
_render_window_override - a fixture that invents its own state proves nothing about the product, which
is the lesson this whole episode is about.
"""
import io, sys, re, pathlib, tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

tmp = pathlib.Path(tempfile.mkdtemp(prefix="replay_"))
import deskpilot as app
app.SETTINGS_FILE = tmp / "s.json"
app.CHATS_FILE = tmp / "c.json"
app.GEN_DIR = tmp / "g"
app.PROMPT_FILE = tmp / "p.md"
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

PASS = FAIL = 0


def check(name, got, want, why=""):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print("PASS %s" % name)
    else:
        FAIL += 1
        print("FAIL %s\n       got  %r\n       want %r\n       %s" % (name, got, want, why))


def truthy(name, cond, why=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS %s" % name)
    else:
        FAIL += 1
        print("FAIL %s\n       %s" % (name, why))


a = app.DeskpilotApp()
# UI callbacks the replay path fires; stubbed because there is no window here. The app is otherwise
# real, so every attribute _render_chat_messages reads is the one the product reads.
a._refresh_ctx_topbar = lambda *x, **k: None
a._autoscroll = lambda *x, **k: None
a._set_status = lambda *x, **k: None
a._update_topbar_labels = lambda *x, **k: None

buf = TranscriptBuffer()
a.chat_text = buf
a._configure_text_tags()
# The app's construction order: ONE renderer at startup, before any drawer exists. Building it after
# minting is what hid the bug from 32 checks on 2026-11-10.
R = HtmlRenderer(buf.tag_map())

MSGS = [
    {"role": "user", "content": "rewrite the file identically"},
    {"role": "assistant", "content": "",
     "tool_calls": [{"id": "t1", "function": {"name": "read_local_file",
                     "arguments": '{"path": "panel_test/alpha.txt"}'}}]},
    {"role": "tool", "tool_call_id": "t1", "name": "read_local_file",
     "content": "alpha line one\nalpha line two\n", "dur": 0.4},
    {"role": "assistant", "content": "The file is three lines.",
     "tool_calls": [{"id": "t2", "function": {"name": "run_shell",
                     "arguments": '{"command": "powershell -NoProfile -Command $b"}'}}]},
    {"role": "tool", "tool_call_id": "t2", "name": "run_shell",
     "content": "ERROR: Command exited with 1", "dur": 1.2},
    {"role": "assistant", "content": "Done - rewrote `panel_test/alpha.txt` with identical content."},
]
chat = {"messages": MSGS, "title": "T", "thinking": "Default", "chat_studio_mode": "off"}

print("=== 1. the fixture reproduces the app's order ===")
truthy("the renderer's boot snapshot knows no drawer tag",
       not any(k.startswith("acc_") for k in R._boot_styles),
       "if this fixture minted drawers first, a frozen style table would be indistinguishable from a "
       "live one and this suite could not fail - the exact blind spot of 2026-11-10")

print("\n=== 2. replay renders, and mints its drawers ===")
try:
    a._render_chat_messages("c1", chat, MSGS)
    raised = None
except Exception as e:
    raised = repr(e)
truthy("_render_chat_messages completed", raised is None, str(raised))
out = R.render(buf)
acc = sum(1 for k in buf.tag_map() if k.startswith("acc_"))
truthy("replay minted accordion tags", acc >= 4, "%d tags" % acc)
hdrs = re.findall(r'data-hook="(acc_[a-f0-9]+_hdr)"', out)
check("one header per drawer reached the HTML", len(hdrs), 4, str(hdrs))


def header_colour(html, hook):
    m = re.search(r'data-hook="%s"[^>]*>\s*<span style="([^"]*)"' % re.escape(hook), html)
    if not m:
        return None
    c = re.search(r"color:(#[0-9A-Fa-f]{6})", m.group(1))
    return c.group(1).upper() if c else None


def header_text(html, hook):
    m = re.search(r'data-hook="%s".{0,260}?</span>' % re.escape(hook), html, re.S)
    return re.sub(r"<[^>]+>", "", m.group(0)) if m else ""


print("\n=== 3. every replayed header carries its hue ===")
# The hue is asserted per header by the label it shows, so a reordering of the transcript cannot make
# these pass by accident. Values are the Tk tag table's, which is what the desktop shows too.
by_label = {}
for h in hdrs:
    txt = header_text(out, h)
    by_label[("shell" if "Shell \u00b7" in txt else
              "tool_call" if "Tool Call" in txt else
              "result")] = header_colour(out, h)
    truthy("header %s is coloured at all" % txt[:34].strip(),
           header_colour(out, h) is not None,
           "an uncoloured header is the reported defect: white text on the body colour")

check("a replayed SHELL call is orange", by_label.get("shell"), app.COL["warning"].upper(),
      "the same hue the live path gives it")
calls = [header_colour(out, h) for h in hdrs if "Tool Call" in header_text(out, h)]
check("a replayed TOOL CALL is blue", calls[0] if calls else None, app.COL["accent"].upper(), "")
results = [header_colour(out, h) for h in hdrs if "Tool Output" in header_text(out, h)]
truthy("replayed results split green / red",
       app.COL["success"].upper() in results and app.COL["danger"].upper() in results,
       str(results))

print("\n=== 4. replay and live agree ===")
# Same renderer, same table: if the two paths ever mint tags through different code, this is where it
# shows. Asserted as equality between paths rather than against a remembered hex.
live_buf = TranscriptBuffer()
a2 = app.DeskpilotApp.__new__(app.DeskpilotApp)
a2.chat_text = live_buf
a2.settings = {"tool_permissions": {}, "chat_font_size": 13}
a2._code_buttons = []; a2._link_marks = []; a2._accordions = {}
a2._pending_tool_output = None
a2._viewing_run_chat = lambda: True
a2._autoscroll = lambda *x, **k: None
a2._configure_text_tags()
RL = HtmlRenderer(live_buf.tag_map())
a2._ui_tool_call_accordion("run_shell", {"command": "go test"})
live_out = RL.render(live_buf)
live_shell = re.search(r'<span style="[^"]*color:(#[0-9A-Fa-f]{6})', live_out)
check("the live path gives a shell call the SAME hue as replay",
      (live_shell.group(1).upper() if live_shell else None), by_label.get("shell"),
      "one classification, two paths - if these diverge the colour is being decided twice")

print("\n%s  %d passed, %d failed" % ("ALL GOOD" if not FAIL else "FAILURES", PASS, FAIL))
sys.exit(1 if FAIL else 0)
