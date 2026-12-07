# -*- coding: utf-8 -*-
r"""Elision and accordion clicks: the two things the HTML layer got wrong at first.

Both bugs were invisible to the other suites because they are DISPLAY-only. A collapsed
drawer's text is still in the buffer and still returned by get() - in Tk and in the
buffer alike - so test_renderer_parity's byte-identical comparison passed either way.
Only the rendered HTML differs, which is exactly what a user sees.

The oracle for "hidden" is measured, not assumed (dev_scripts/_elide.py): a line whose
characters are all elided reports displaychars=None from Tk, i.e. it occupies no display
line at all. So the HTML must OMIT it, not emit an empty div - an empty div would leave a
blank row where Tk shows nothing, and every collapsed tool drawer would look like a gap
between paragraphs.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import deskpilot as app
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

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


class Stub:
    """The slice of DeskpilotApp the accordion code touches."""

    def __init__(self):
        self.chat_text = TranscriptBuffer(app=self)
        self.settings = {}
        self._accordions = {}
        self._archive_expanded = {}
        self._code_buttons = []
        self._link_marks = []
        self._image_thumbs = []

    def _autoscroll(self):
        pass

    def _toggle_accordion(self, sid):
        # Call the REAL method, unbound, so the collapse bookkeeping under test is the
        # app's, not a re-implementation in this file.
        return app.DeskpilotApp._toggle_accordion(self, sid)


app.MarkdownStream._avail_chars = lambda self: 90
s = Stub()
buf = s.chat_text
# The app's own tag table, not a fixture I typed.
app.DeskpilotApp._configure_text_tags(s)
ren = HtmlRenderer(buf.tag_map())

print("=== 1. an expanded accordion shows header AND body ===")
buf.insert("end", "intro line\n", ["body"])
sid = app.DeskpilotApp._add_accordion(s, "\u25c0 Tool: run_shell", "#3B82F6", True)
buf.insert("end", "SECRET-BODY-LINE\n", [sid + "_body"])
buf.insert("end", "after line\n", ["body"])
html = ren.render(buf)
check("expanded: body text is in the HTML", "SECRET-BODY-LINE" in html, html[:400])
check("expanded: header is present", "Tool: run_shell" in html, html[:400])

print("\n=== 2. collapsing it REMOVES the body from the HTML ===")
s._toggle_accordion(sid)
html2 = ren.render(buf)
check("collapsed: body text is GONE from the HTML",
      "SECRET-BODY-LINE" not in html2, html2[:600])
check("collapsed: the header is still there", "Tool: run_shell" in html2, html2[:300])
check("collapsed: surrounding text is untouched",
      "intro line" in html2 and "after line" in html2, html2[:400])
gap = html2.split("Tool: run_shell")[-1].split("after line")[0] if \
    "Tool: run_shell" in html2 and "after line" in html2 else ""
check("collapsed: no empty placeholder div emitted for the hidden line",
      'class="blank"' not in gap, gap[:200])

print("\n=== 3. re-expanding restores it (state is not one-way) ===")
s._toggle_accordion(sid)
html3 = ren.render(buf)
check("re-expanded: body is back", "SECRET-BODY-LINE" in html3, html3[:400])

print("\n=== 4. the header is clickable and routes to the app's handler ===")
check("header carries a data-hook naming the bound tag",
      'data-hook="%s_hdr"' % sid in html3, html3[:600])
check("and is marked clickable for the cursor", "clickable" in html3, html3[:300])
bound = buf.tag_bind(sid + "_hdr", "<Button-1>")
check("the app really did bind <Button-1> to the header tag", callable(bound), bound)
# Clicking must actually toggle, through the recorded binding rather than JS logic.
before = "SECRET-BODY-LINE" in ren.render(buf)
bound(None)
after = "SECRET-BODY-LINE" in ren.render(buf)
check("invoking the recorded handler collapses the drawer",
      before and not after, "before=%s after=%s" % (before, after))
bound(None)
check("and invoking it again re-expands", "SECRET-BODY-LINE" in ren.render(buf))

print("\n=== 5. elide is read LIVE, not snapshotted at construction ===")
# The bug that made the whole mechanism dead: HtmlRenderer was built once with the tag
# table as it stood at boot, so a tag minted later (every accordion mints two) had no
# entry there and elide was never seen. A renderer constructed with an EMPTY table must
# still hide the body, because it reads the sink's table at render time.
fresh = HtmlRenderer({})
s._toggle_accordion(sid)                     # collapse
check("empty-table renderer still omits the collapsed body",
      "SECRET-BODY-LINE" not in fresh.render(buf), fresh.render(buf)[:500])
s._toggle_accordion(sid)                     # expand
check("control: that same renderer DOES render it when expanded",
      "SECRET-BODY-LINE" in fresh.render(buf),
      "if this fails the renderer emits nothing and check 5 is vacuous")

print("\n=== 6. archive drawers keep their state in the app, not in JS ===")
# _toggle_accordion also maintains _archive_expanded, which decides what gets RENDERED
# on the next load. A JS-only collapse would desync it.
s._accordions[sid]["archive"] = ("chat-1", 7)
opened = s._archive_expanded.setdefault("chat-1", set())
opened.add(7)
s._toggle_accordion(sid)                     # collapse -> must discard from tracker
check("collapsing an archive drawer updates the expansion tracker",
      7 not in opened, opened)
s._toggle_accordion(sid)                     # expand -> must re-add
check("expanding puts it back", 7 in opened, opened)

print("\n=== 7. controls: this suite can fail ===")
_f0 = FAIL
check("(deliberate) this one MUST fail", False, "expected failure")
check("control: the harness recorded it", FAIL - _f0 == 1, FAIL - _f0)
FAIL -= 1
fails.remove("(deliberate) this one MUST fail")
buf.tag_configure(sid + "_body", elide=False)
check("control: with elide off the body IS rendered (so section 2 measured something)",
      "SECRET-BODY-LINE" in ren.render(buf), ren.render(buf)[:300])

print("\n%d passed, %d failed" % (PASS, FAIL))
if fails:
    print("FAILURES: %s" % fails)
sys.exit(1 if FAIL else 0)
