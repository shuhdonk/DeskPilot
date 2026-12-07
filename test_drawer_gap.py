# -*- coding: utf-8 -*-
r"""v1.2.79: a collapsed drawer must not leave a phantom gap.

Owner screenshot 2026-11-12: several hundred px of empty transcript under "Thought for 4.8s".

Cause: _line_hidden() only looked at a line's SPANS. A paragraph break has none, so it was never
hidden and emitted <div class="blank"> - which CSS sizes at calc(var(--cfs)*1.62) plus margin,
~25px at a 13px chat font. Reasoning sections are long prose WITH paragraph breaks, so every break
inside a collapsed drawer became a 25px gap. In Tk the elide tag covers the newline characters too,
so collapsing removes their vertical space entirely; the renderer disagreed with Tk.

Fix at the shared point: keep the newline's own tags (the nl entries carry them; the grouping loop
threw them away) and let a span-less line ask whether ITS terminator was elided. Both the live
streaming path and the replay path call _emit, so this cannot fix one and miss the other - the
failure class this project already has a suite about (drawer colours fixed live, vanished on replay).
"""
import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:200]))
    ok += bool(cond)
    fail += (not cond)


def blanks(h):
    return h.count('class="blank"')


# The buffer mimics Tk's phantom final newline, so EVERY render ends with one blank row that has
# nothing to do with paragraph breaks. Measuring it once beats hardcoding it into each expectation.
BASE = blanks(HtmlRenderer(TranscriptBuffer().tag_map()).render(
    (lambda b: (b.insert("end", "x\n", ["asst_body"]), b)[1])(TranscriptBuffer())))
print("baseline trailing blank rows per render: %d\n" % BASE)


def drawer(prose, collapse=True, hdr="acc_1_hdr", body="acc_1_body"):
    b = TranscriptBuffer()
    b.insert("end", "Deskpilot\n", ["asst_hdr"])
    b.insert("end", "\u25b8 Thought for 4.8s\n", [hdr])
    b.insert("end", prose, [body])
    if collapse:
        b.tag_config(body, elide=True)
    b.insert("end", "\n")
    b.insert("end", "The actual answer.\n", ["asst_body"])
    r = HtmlRenderer(b.tag_map())
    return r.render(b), r


PROSE = ("Let me think about this.\n\nFirst consideration.\n\nSecond one.\n\nThird.\n")
# PROSE has 3 paragraph breaks INSIDE the drawer. The buffer then gets one more "\n" with no tags,
# which is the separator between the drawer and the answer - Tk DOES display that row, so parity
# means collapsed must emit exactly 1 blank (the separator) and expanded exactly 4.

# ── the bug itself ───────────────────────────────────────────────────────────
h, _ = drawer(PROSE, collapse=True)
print(h, "\n")
check("collapsed drawer emits only the separator blank, not one per paragraph break",
      blanks(h) - BASE == 1, blanks(h) - BASE)
check("collapsed drawer leaks no prose", "Let me think" not in h and "Third." not in h)
check("the answer after the drawer still renders", "The actual answer" in h)
check("the collapsed header is still visible", "Thought for 4.8s" in h)

# ── the counter-control: expanded must keep its paragraph spacing ────────────
he, _ = drawer(PROSE, collapse=False)
check("EXPANDED drawer keeps all 4 blanks (spacing is not globally suppressed)",
      blanks(he) - BASE == 4, blanks(he) - BASE)
check("expanded drawer shows the prose", "First consideration" in he)

# ── a blank line OUTSIDE any drawer is untouched ────────────────────────────
b = TranscriptBuffer()
b.insert("end", "para one\n", ["asst_body"])
b.insert("end", "\n")
b.insert("end", "para two\n", ["asst_body"])
h2 = HtmlRenderer(b.tag_map()).render(b)
check("an ordinary blank line still emits one blank div", blanks(h2) - BASE == 1,
      blanks(h2) - BASE)

# ── mixed: blank inside the drawer AND after it ─────────────────────────────
b = TranscriptBuffer()
b.insert("end", "\u25b8 Tool Output\n", ["acc_2_hdr"])
b.insert("end", "line a\n\nline b\n", ["acc_2_body"])
b.tag_config("acc_2_body", elide=True)
b.insert("end", "\n")
b.insert("end", "after\n", ["asst_body"])
h3 = HtmlRenderer(b.tag_map()).render(b)
check("collapsed tool drawer: its 1 internal blank is gone, separator remains",
      blanks(h3) - BASE == 1, h3)
check("and the text after it survives", "after" in h3)

# ── the mechanism, directly ─────────────────────────────────────────────────
r = HtmlRenderer(TranscriptBuffer().tag_map())
r._live = {"acc_1_body": {"elide": True}}
check("_line_hidden hides a span-less line whose terminator is elided",
      r._line_hidden({"spans": [], "tags": (), "nl_tags": ("acc_1_body",)}) is True)
check("_line_hidden keeps a span-less line whose terminator is NOT elided",
      r._line_hidden({"spans": [], "tags": (), "nl_tags": ("asst_body",)}) is False)
check("_line_hidden with no nl_tags at all stays visible (fail-open, not fail-hidden)",
      r._line_hidden({"spans": [], "tags": ()}) is False)
check("a line with real elided text is still hidden (the pre-existing rule)",
      r._line_hidden({"spans": [{"text": "x", "tags": ("acc_1_body",)}],
                      "tags": ("acc_1_body",)}) is True)

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
