# -*- coding: utf-8 -*-
r"""PROOF OF THE ARCHITECTURE: one renderer, two sinks.

The whole web port rests on this claim: the app's existing MarkdownStream + render_inline
can render into a non-Tk buffer and produce output identical to what Tk produces. If it
holds, the web UI reuses ~2,000 lines of battle-tested renderer and only adds a
buffer->HTML step. If it does not hold, the renderer must be rewritten in JS, which is
the plan the SOW originally had - and which this file exists to make unnecessary or to
rule out early, not to discover in Phase 7.

Method: drive the REAL MarkdownStream against (a) a real tk.Text and (b) a
TranscriptBuffer, with the same app-shaped stub, feeding the same markdown in the same
token-sized pieces. Then compare the visible text and the tag layout.

Anything that needs a widget (code buttons, images) is stubbed at the seam, exactly as
the web shell will stub it, so this also tells me what the shell must provide.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
import deskpilot as app
from transcript_buffer import TranscriptBuffer

PASS = FAIL = 0
bad = []


def check(name, a, b, note=""):
    global PASS, FAIL
    if a == b:
        PASS += 1
        return
    FAIL += 1
    bad.append("%s\n      tk=%r\n      buf=%r" % (name, a, b))
    print("FAIL  %s\n      tk=%r\n      buf=%r" % (name, a, b))


# ── the two sinks ──────────────────────────────────────────────────────────
root = tk.Tk()
root.withdraw()
real_widget = tk.Text(root)
real_widget.tag_configure("body", font=("Segoe UI", 11))
buf_widget = TranscriptBuffer()
buf_widget._configure_like = None


class FakeApp:
    """The slice of DeskpilotApp that MarkdownStream + render_inline actually use.

    Deliberately minimal: if this needs to grow, that growth IS the interface the web
    shell must implement, and I want to see it here rather than as an AttributeError in
    a worker thread at 2am.
    """

    def __init__(self, widget):
        self.chat_text = widget
        self.settings = {}
        self._code_buttons = []
        self._link_marks = []
        self._avail_override = 90          # deterministic width for both sinks

    # MarkdownStream calls these; both are UI-side-effects the test does not care about
    def _add_code_button(self, *a, **k):
        return None

    def _register_link(self, *a, **k):
        return None

    def _avail_chars(self):
        return self._avail_override


app_a = FakeApp(real_widget)
app_b = FakeApp(buf_widget)
# MarkdownStream reads app._avail_chars via the class; make it a plain function on both
app.MarkdownStream._avail_chars = lambda self: 90

MD = [
    # heading, paragraph with inline, list, nested emphasis
    "# Title\n\n",
    "Some **bold** and *italic* and `code` text.\n\n",
    "- first item\n- second **item**\n- third\n\n",
    "```python\nprint('hi')\nfor i in range(3):\n    pass\n```\n\n",
    "| a | b |\n|---|---|\n| 1 | 2 |\n\n",
    "> quoted line\n> more quote\n\n",
    "1. one\n2. two\n\n",
    "Final paragraph with a [link](http://example.com) and **trailing bold**.\n",
]

# Feed identically, in small pieces, to exercise the streaming path.
ms_a = app.MarkdownStream(app_a)
ms_b = app.MarkdownStream(app_b)
for chunk in MD:
    for i in range(0, len(chunk), 7):        # token-ish slices
        piece = chunk[i:i + 7]
        ms_a.feed(piece)
        ms_b.feed(piece)
ms_a.finish()
ms_b.finish()

tk_text = real_widget.get("1.0", "end-1c")
buf_text = buf_widget.content()

print("=== 1. visible text must be identical ===")
check("rendered text matches", tk_text, buf_text)
if tk_text != buf_text:
    # Show the first divergence - a full diff of a 400-char block is useless.
    for i, (x, y) in enumerate(zip(tk_text, buf_text)):
        if x != y:
            print("      first difference at %d: tk=%r buf=%r" % (i, tk_text[max(0, i-40):i+40],
                                                                  buf_text[max(0, i-40):i+40]))
            break
    print("      lengths: tk=%d buf=%d" % (len(tk_text), len(buf_text)))

print("\n=== 2. the tag layout must be identical ===")
tags = sorted(set(real_widget.tag_names()) | set(buf_widget.tag_names()))
print("  tags seen: %s" % tags)
for t in tags:
    if t.startswith("__embedded"):
        continue
    r_a = tuple(str(x) for x in real_widget.tag_ranges(t))
    r_b = tuple(buf_widget.tag_ranges(t))
    check("tag_ranges(%s)" % t, r_a, r_b)

print("\n=== 3. control: the comparison can fail ===")
# Without this, a green section 1 could mean "identical" or "the comparison is broken".
# Drive check() with values that must differ, require it to notice, then roll the
# deliberate failure out of the tally so the summary reflects the renderer.
_f0 = FAIL
check("(deliberate) this one MUST fail", tk_text, "x", "expected failure")
check("control: the harness noticed", FAIL - _f0, 1)
FAIL -= 1
divergence_note = bad.pop() if bad and "expected failure" in bad[-1] else None

print("\n=== 4. what the web shell must provide (the discovered interface) ===")
needed = sorted(set(dir(ms_a)) - set(dir(ms_b)) | set())
print("  MarkdownStream touched on app: see FakeApp above")
print("  embedded objects in buffer: %d" % len(buf_widget.embedded()))
print("  embedded objects in tk:     %d" % len(real_widget.winfo_children()))

print("\n=== 5. the HTML layer's input: runs with tags ===")
runs = buf_widget.runs()
print("  runs: %d  (tk has no equivalent - this is the buffer's own structure)" % len(runs))
sample = [(t[:34], tg) for t, tg in runs[:8]]
for s in sample:
    print("    %r %s" % s)

root.destroy()

print("\n=== SUMMARY ===")
print("%d passed, %d failed" % (PASS, FAIL))
if bad:
    print("\n".join("  " + b for b in bad[:6]))
sys.exit(1 if FAIL else 0)
