# -*- coding: utf-8 -*-
r"""Chat bubbles: the user's turns right-aligned in a bubble, everything the model produced flush
left. (Owner's screenshot.)

WHY THIS IS A RENDERER CHANGE AND NOT CSS. The transcript is one flat list of block elements built
from Tk tag runs, so there is no element that means "this whole answer". Right-aligning individual
lines would give every paragraph, drawer and code block its own separate bubble, which is not what
a turn looks like. So transcript_html groups consecutive same-role blocks into one .turn container
and the CSS styles that.

THE ROLE TEST. A line is the user's only if it carries the tags render_user_message writes:
"user_hdr" (the sender) or "body" (the text). Everything else is model-side - asst_body, the
accordion drawers, reasoning, headings, code, tables, notes. That is the same asymmetry _QUOTABLE
already encodes for C7, and it is deliberately NOT "role of the message" because the renderer never
sees messages, only tags.

THE BLANK-LINE RULE, which is the subtle part. Blank lines are spacing and they sit BETWEEN a user
turn and the reply after it. If a blank joined its neighbours' group it would open a bubble, close
it, and reopen it - visible as a gap inside the user's box. So blanks join the group they follow and
are emitted AFTER it, outside the bubble.

WHAT IS NOT TOUCHED, and is asserted here rather than trusted: elision (a fully-hidden line emits
nothing), the accordion click hooks, data-quote, and the streaming path. The shell re-renders the
whole buffer on every push, so grouping must be a pure function of the buffer or bubbles would
flicker mid-stream.
"""
import io
import pathlib
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


import deskpilot as app                                        # noqa: E402
from transcript_buffer import TranscriptBuffer                 # noqa: E402
from transcript_html import HtmlRenderer, _USER_TAGS           # noqa: E402

app.MarkdownStream._avail_chars = lambda self: 90
TAGS = ("body", "asst_body", "user_hdr", "asst_hdr", "h1", "h2", "h3", "code_block", "quote",
        "table_row", "table_hdr", "table_border", "inline_code", "bold", "italic", "link",
        "dim", "error", "note", "marker", "managed", "rule", "reason_hdr", "reason_body")


def render(inserts):
    """inserts: list of (text, tags). Rendered through the real buffer + renderer."""
    buf = TranscriptBuffer()
    for t in TAGS:
        buf.tag_configure(t, foreground="#CCCCCC")
    for text, tags in inserts:
        buf.insert("end", text, tuple(tags))
    return HtmlRenderer(buf.tag_map()).render(buf)


def user_turn(name="You", text="the question"):
    """Exactly what render_user_message writes: a header line, the body, then a blank."""
    return [("%s\n" % name, ["user_hdr"]), (text + "\n", ["body"]), ("\n", [])]


def asst_turn(text="an answer"):
    md = "```python\nprint(1)\n```\n\n"
    buf = TranscriptBuffer()
    for t in TAGS:
        buf.tag_configure(t, foreground="#CCCCCC")

    class Sink:
        def __init__(s):
            s.chat_text = buf
            s.settings = {}
            s._code_buttons = []
            s._link_marks = []
        def _add_code_button(s, *a, **k):
            return None
        def _register_link(s, *a, **k):
            return None

    st = app.MarkdownStream(Sink())
    st.body_tag = "asst_body"          # the assistant paths set this; the default is "body"
    st.feed(text + "\n\n" + md)
    st.finish()
    return HtmlRenderer(buf.tag_map()).render(buf)


print("=== 1. the role split ===")
check("_USER_TAGS is exactly the user-turn vocabulary",
      _USER_TAGS == frozenset({"user_hdr", "body"}), sorted(_USER_TAGS))
h = render(user_turn())
check("a user turn becomes one .turn.user", h.count('<div class="turn user">') == 1, h[:400])
check("and nothing is left outside it except spacing",
      h.count('<div class="turn asst">') == 0, h[:400])

print("\n=== 2. consecutive model blocks share ONE container ===")
h = asst_turn("Look at this")
check("the prose, the heading-free code block and its blanks are one .turn.asst",
      h.count('<div class="turn asst">') == 1, h[:600])
check("the code block is INSIDE the model group",
      h.index('<div class="turn asst">') < h.index('class="code_block"'), h[:600])
check("no user bubble is invented for model content", 'class="turn user"' not in h, h[:300])

print("\n=== 3. a real exchange: user, model, user, model ===")
buf = TranscriptBuffer()
for t in TAGS:
    buf.tag_configure(t, foreground="#CCCCCC")
for text, tags in (user_turn("You", "first question")
                   + [("Answer one.\n", ["asst_body"]), ("\n", [])]
                   + user_turn("You", "second question")
                   + [("Answer two.\n", ["asst_body"])]):
    buf.insert("end", text, tuple(tags))
h = HtmlRenderer(buf.tag_map()).render(buf)
check("exactly two user bubbles", h.count('<div class="turn user">') == 2, h[:800])
check("exactly two model groups", h.count('<div class="turn asst">') == 2, h[:800])
check("they alternate in the right order",
      [m for m in __import__("re").findall(r'class="turn (\w+)"', h)]
      == ["user", "asst", "user", "asst"],
      __import__("re").findall(r'class="turn (\w+)"', h))
# Slice to the NEXT turn marker, not to the first "</div>": a turn CONTAINS nested divs (the
# user_hdr, the body), so splitting on "</div>" stops inside the bubble and the text after the cut
# is invisible to the check. This failed on correct output.
def turn_body(html, which, n=1):
    parts = html.split('<div class="turn %s">' % which)
    if len(parts) <= n:
        return ""
    body = parts[n]
    for stop in ('<div class="turn ',):
        if stop in body:
            body = body[:body.index(stop)]
    return body


check("each question is inside its own bubble, not merged",
      "first question" in turn_body(h, "user", 1)
      and "second question" in turn_body(h, "user", 2)
      and "second question" not in turn_body(h, "user", 1), h[:900])

print("\n=== 4. blank lines stay OUTSIDE the bubbles ===")
h = render(user_turn() + [("reply\n", ["asst_body"])])
user_block = h.split('<div class="turn user">')[1].split('<div class="turn asst">')[0]
# "Is the spacer inside the bubble?" is a NESTING question, so ask it with nesting: at the point the
# blank appears, every div opened so far must be closed. Slicing to the next turn cannot answer it -
# the slice necessarily includes the spacer that sits BETWEEN turns, which is exactly what the check
# claimed to forbid, so it failed on correct output.
_at_blank = h.index('<div class="blank">')
check("the spacer is not nested inside any bubble",
      h[:_at_blank].count("<div") == h[:_at_blank].count("</div>"),
      "open=%d close=%d" % (h[:_at_blank].count("<div"), h[:_at_blank].count("</div>")))
check("the user bubble closes before the spacer", user_block.rstrip().endswith("</div>"),
      user_block[-160:])
check("the spacer is emitted between the groups",
      h.index('class="blank"') > h.index('<div class="turn user">')
      and h.index('class="blank"') < h.index('<div class="turn asst">'), h[:600])
check("nothing is dropped: every source line still appears",
      "the question" in h and "reply" in h, h[:400])

print("\n=== 5. the invariants the grouping must not break ===")
# Elision: a fully-hidden line emits NOTHING (test_elision's rule, re-asserted here because the
# grouping pass is a new place a placeholder could sneak in).
buf = TranscriptBuffer()
for t in TAGS:
    buf.tag_configure(t, foreground="#CCCCCC")
buf.insert("end", "You\n", ("user_hdr",))
buf.insert("end", "visible text\n", ("body",))
buf.insert("end", "hidden line\n", ("acc_1_body",))
# elide is a TAG property set via tag_configure (TranscriptBuffer.tag_add takes no elide kwarg),
# and the renderer reads it live from the tag table - the same mechanism test_elision.py pins.
buf.tag_configure("acc_1_body", elide=True)
h = HtmlRenderer(buf.tag_map()).render(buf)
check("an elided line still emits nothing", "hidden line" not in h, h[:500])
check("and no empty placeholder div replaces it",
      h.count('<div class="blank"></div>') <= 1, h[:500])

# Accordion clickability: the hook lives on the header, which now sits inside a group.
# The click hook comes from a tag BINDING, not from the tag existing: _clickable_tag looks for a
# recorded <Button-1> binding, which is how _add_accordion marks a header. tag_configure alone
# renders the line with no data-hook, so the fixture has to bind it the way the app does.
buf = TranscriptBuffer()
for t in TAGS + ("acc_9_hdr", "acc_9_body"):
    buf.tag_configure(t, foreground="#CCCCCC")
buf.insert("end", "Used 3 tools\n", ("acc_9_hdr",))
buf.insert("end", "detail\n", ("acc_9_body",))
buf.tag_bind("acc_9_hdr", "<Button-1>", lambda e: None)
h = HtmlRenderer(buf.tag_map()).render(buf)
check("accordion headers keep their click hook inside a group",
      "data-hook" in h, h[:400])

# C7's data-quote must survive the new wrapper.
h = render([("prose the user can quote\n", ["asst_body"])])
check("data-quote survives the bubble wrapper", 'data-quote="1"' in h, h[:300])
check("and it is on the block, not on the turn container",
      '<div class="turn asst" data-quote' not in h, h[:300])

print("\n=== 6. streaming: grouping is a pure function of the buffer ===")
# The shell re-renders the WHOLE buffer on every push (web_main renders then diffs the html). If
# grouping depended on anything but the buffer, a bubble would open and close mid-stream.
partial = render([("You\n", ["user_hdr"]), ("half an idea\n", ["body"])])
final = render([("You\n", ["user_hdr"]), ("half an idea\n", ["body"]),
                ("\n", []), ("Now the model speaks.\n", ["asst_body"])])
check("a growing user turn stays in one bubble",
      partial.count('<div class="turn user">') == 1, partial[:300])
check("the same prefix renders identically twice",
      render([("You\n", ["user_hdr"]), ("half an idea\n", ["body"])]) == partial)
check("the model group appears only when model content exists",
      'class="turn asst"' not in partial and 'class="turn asst"' in final,
      "%r / %r" % (partial[:200], final[:200]))

print("\n=== 7. an empty transcript produces no empty containers ===")
check("nothing inserted yields no turn divs", render([]).count('class="turn') == 0,
      repr(render([]))[:200])
check("a lone blank line yields no bubble either",
      render([("\n", [])]).count('class="turn') == 0, repr(render([("\n", [])]))[:200])

print("\n=== 8. the browser half: does it actually LOOK right ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the visual result is UNVERIFIED. ***")
    print("CHAT BUBBLES OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1)

# Built through the real renderer, and the model turns use asst_turn() so each one carries prose AND
# a fenced code block - the case the grouping exists for. A fixture made of plain asst_body lines
# could not show whether a code block joined its answer's group or escaped it.
BODY = "\n".join([
    render(user_turn("You", "Why is the build red?")),
    asst_turn("Because the tests were stale."),
    render(user_turn("You", "Fix it please")),
    asst_turn("Done."),
]).replace("\n", "")
doc = B.shell_doc(chrome={"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "",
                                     "running": False, "selected": True}],
                          "current": "a1", "busy": False, "html": BODY,
                          "project": None, "model": "m", "server": "s", "version": "t",
                          "ctx_pct": 10, "ctx_used": 100, "ctx_window": 1000, "ctx_text": "",
                          "msgs": 4, "status": "", "speed": "", "tps": "", "ttft": "",
                          "thinking": "Default", "temperature": "0.7", "studio": "off",
                          "prompt_on": True, "tools": [], "tools_off": False,
                          "attachments": [], "mcp": [], "search_hits": [], "search_note": "",
                          "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
                          "sidebar_collapsed": False, "panel_open": False},
                  transcript=BODY)
r = B.run_html(doc, r"""
  const out = {};
  const tr = document.getElementById("transcript");
  const users = [...tr.querySelectorAll(".turn.user")];
  const asst  = [...tr.querySelectorAll(".turn.asst")];
  out.userCount = users.length;
  out.asstCount = asst.length;

  const box = tr.getBoundingClientRect();
  const tcs = getComputedStyle(tr);
  const padL = parseFloat(tcs.paddingLeft) || 0, padR = parseFloat(tcs.paddingRight) || 0;
  const right = (e) => e.getBoundingClientRect().right;
  const left  = (e) => e.getBoundingClientRect().left;
  /* Measured against the CONTENT box, not the border box: the pane has 14px of horizontal padding,
     so comparing to box.right/box.left is off by that much and failed on a correctly laid-out page.
     The real signal is that both sides share a right edge (the model's, at the content edge) while
     the user's left edge is pushed in. */
  const contentL = box.left + padL;
  /* The RIGHT edge is measured against the model side's own right edge, not box.right - padR: the
     pane reserves a vertical scrollbar gutter inside its content box, so the arithmetic target sits
     ~10px right of where any child can actually reach, and the check failed on a page that was
     aligned correctly. "Same right edge as the model, indented on the left" is the property that
     matters, and it is now stated directly. */
  const modelR = asst.length ? right(asst[0]) : 0;
  /* Indent is reported as a RATIO of the content box so the threshold below is stated against the
     cap rather than against a magic pixel count. The cap is a PERCENTAGE, so the maximum possible
     indent for a content-filling bubble is exactly (100 - cap)%: 8% under the old 92% cap, 33% at
     the current 67%. That is why the old hardcoded `> 15% of pane` assertion had to go - it was
     unreachable once the cap passed 85%, and it would be unreachable again if the cap were ever
     widened past that. The property being pinned is "flush right and indented on the left", which
     is what makes it read as a user bubble rather than a full-width block. */
  out.userIndentRatio = users.length
      ? Math.min(...users.map(u => (left(u) - contentL) / (box.width - padL - padR))) : -1;
  /* Boolean form for the equality-driven check loop below; the ratio is reported so a failure
     says how far off it was. 3% floor: the cap is 67%, so a content-filling bubble is indented
     33% and this still fails outright if the bubble ever goes full-width (indent 0). */
  out.userIsIndented = out.userIndentRatio > 0.03;
  out.userIsRight = users.length === 2 && asst.length
      && users.every(u => Math.abs(modelR - right(u)) < 2
                     && (left(u) - contentL) > 0);
  out.asstIsLeft = asst.length === 2
      && asst.every(a => Math.abs(left(a) - contentL) < 2);
  out.rightEdgesAlign = users.length && asst.length
      && Math.abs(right(users[0]) - right(asst[0])) < 2;
  out.userNarrower = users.length && asst.length
      && right(users[0]) - left(users[0]) < right(asst[0]) - left(asst[0]);

  /* The bubble is the MESSAGE, so measure the last child. The first child is the sender line, which
     the CSS deliberately strips of bubble chrome - measuring firstElementChild read that and
     reported "no background" on a bubble that had one. */
  const last = users.length ? users[0].lastElementChild : null;
  const cs = last ? getComputedStyle(last) : null;
  out.bubbleHasBackground = !!cs && cs.backgroundColor !== "rgba(0, 0, 0, 0)";
  out.bubbleIsRounded = !!cs && parseFloat(cs.borderTopLeftRadius) > 0;
  out.bubbleHasBorder = !!cs && parseFloat(cs.borderTopWidth) > 0;
  const hdr = users.length ? users[0].querySelector(".user_hdr") : null;
  out.senderIsDemoted = !!hdr && getComputedStyle(hdr).backgroundColor === "rgba(0, 0, 0, 0)";
  /* The model's PROSE must carry no bubble chrome. Not lastElementChild: a model group ends with
     its code block, and a code block legitimately has its own background - measuring it reported a
     bubble where there was none. */
  const prose = asst.length ? asst[0].querySelector(".asst_body") : null;
  out.asstHasNoBubble = !!prose
      && getComputedStyle(prose).backgroundColor === "rgba(0, 0, 0, 0)";
  const cb = asst.length ? asst[0].querySelector(".code_block") : null;
  out.codeBlockKeepsItsOwnBox = !!cb
      && getComputedStyle(cb).backgroundColor !== "rgba(0, 0, 0, 0)";

  /* The whole answer is ONE container, so a multi-block reply has no gap between its parts. */
  out.modelGroupHoldsCode = !!tr.querySelector(".turn.asst .code_block");
  out.noStrayBlocks = [...tr.children].every(el =>
      el.classList.contains("turn") || el.classList.contains("blank"));
  return out;
""")
for k, want, why in [
    ("userCount", 2, "two user turns"),
    ("asstCount", 2, "two model turns"),
    ("userIsRight", True, "the bubble hugs the content right edge and is indented on the left"),
    # Stated as a ratio so it tracks the cap instead of a magic pixel count: 92% cap means a
    # content-filling bubble can only ever be indented ~8%, so the old 15% threshold was
    # unreachable. Still fails if the bubble ever goes full-width (indent 0) or stops hugging right.
    ("userIsIndented", True, "the bubble is visibly inset from the left, which is what makes it "
                             "read as a user bubble rather than a full-width block"),
    ("asstIsLeft", True, "model content starts at the content left edge"),
    ("rightEdgesAlign", True, "both sides share a right edge - the asymmetry is the indent, not a "
                              "different measure"),
    ("bubbleHasBorder", True, "the bubble reads as one object"),
    ("senderIsDemoted", True, "the sender line stays inside the bubble but loses its own box"),
    ("userNarrower", True, "a bubble is narrower than the full measure, which is what makes it read "
                           "as a bubble"),
    ("bubbleHasBackground", True, "the user's turn must look like a container (color-mix must "
                                  "actually resolve, or this is silently transparent)"),
    ("bubbleIsRounded", True, "and read as one object"),
    ("asstHasNoBubble", True, "the model's prose stays flush and unboxed, per the screenshot"),
    ("codeBlockKeepsItsOwnBox", True, "grouping must not swallow the styling of what it contains"),
    ("modelGroupHoldsCode", True, "a code block belongs to the answer it is part of"),
    ("noStrayBlocks", True, "every top-level child is a turn or a spacer - nothing escaped the "
                            "grouping"),
]:
    check(k, r.get(k) == want, "got %r  (%s)" % (r.get(k), why))
print("   indent ratio: %r" % (r.get("userIndentRatio"),))
errs = r.get("__dpErrors") or []
check("no page errors", not errs, errs[:4])

# ── 9. ONE BUBBLE PER TURN, not one per block ───────────────────────────────────────────────
# A message sent with an attachment arrives as TWO text blocks - the typed words, then the
# "[Attached image: …]" placeholder. Boxing each one made a single message read as two stacked
# messages, and the owner's typed text appeared to have been lost: it sat in its own bubble above the
# attachment, off the top of the view (2026-11-10: "what is that reply from the model, I just said
# attaching an image as a test"). The store was checked first - the text was always there, so this was
# a presentation bug, not a data one.
MULTI = render([("You\n", ["user_hdr"]),
                ("just attaching as a test\n", ["body"]),
                ("[Attached image: Screenshot 2026-11-09 071039.jpg]\n", ["body"])])
MDOC = B.shell_doc(chrome={"chats": [{"id": "a1", "title": "T", "msgs": 1, "project": "",
                                      "running": False, "selected": True}],
                           "current": "a1", "busy": False, "html": MULTI,
                           "project": None, "model": "m", "server": "s", "version": "t",
                           "ctx_pct": 10, "ctx_used": 100, "ctx_window": 1000, "ctx_text": "",
                           "msgs": 1, "status": "", "speed": "", "tps": "", "ttft": "",
                           "thinking": "Default", "temperature": "0.7", "studio": "off",
                           "prompt_on": True, "tools": [], "tools_off": False,
                           "attachments": [], "mcp": [], "search_hits": [], "search_note": "",
                           "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
                           "sidebar_collapsed": False, "panel_open": False},
                   transcript=MULTI)
mr = B.run_html(MDOC, r"""
  const cs = el => getComputedStyle(el);
  const px = v => Math.round(parseFloat(v) || 0);
  const turn = document.querySelector('.transcript .turn.user');
  const blocks = [...turn.querySelectorAll(':scope > *')]
      .filter(el => !el.classList.contains('user_hdr') && !el.classList.contains('blank'));
  const seams = [];
  for (let i = 1; i < blocks.length; i++) {
    const p = blocks[i - 1], c = blocks[i];
    const rp = p.getBoundingClientRect(), rc = c.getBoundingClientRect();
    seams.push({gap: Math.round(rc.top - rp.bottom),
                prevBottomBorder: px(cs(p).borderBottomWidth),
                curTopBorder: px(cs(c).borderTopWidth),
                prevBottomRadius: px(cs(p).borderBottomLeftRadius),
                curTopRadius: px(cs(c).borderTopLeftRadius),
                sameSurface: cs(p).backgroundColor === cs(c).backgroundColor});
  }
  return {blocks: blocks.length,
          typedKept: /just attaching/.test(turn.textContent || ''),
          placeholderKept: /Attached image/.test(turn.textContent || ''),
          seams: seams,
          /* the group's OUTER corners must stay rounded, or it stops reading as a bubble */
          firstTopRadius: blocks.length ? px(cs(blocks[0]).borderTopLeftRadius) : 0,
          lastBottomRadius: blocks.length
              ? px(cs(blocks[blocks.length - 1]).borderBottomRightRadius) : 0};
""")
print("\n=== 9. a multi-part message is ONE bubble ===")
ms = mr.get("seams") or []
check("both blocks are kept", mr.get("blocks") == 2, "got %r" % mr.get("blocks"))
check("the typed text survives", mr.get("typedKept") is True,
      "the text was never lost by the app - it was hidden by the layout")
check("the attachment placeholder survives", mr.get("placeholderKept") is True, "")
check("no gap between the blocks", bool(ms) and all(s["gap"] == 0 for s in ms), str(ms))
check("no border across the seam",
      bool(ms) and all(not s["prevBottomBorder"] and not s["curTopBorder"] for s in ms), str(ms))
check("corners square where the blocks meet",
      bool(ms) and all(not s["prevBottomRadius"] and not s["curTopRadius"] for s in ms), str(ms))
check("one continuous surface colour", bool(ms) and all(s["sameSurface"] for s in ms), str(ms))
check("the group's outer corners stay rounded",
      mr.get("firstTopRadius", 0) > 0 and mr.get("lastBottomRadius", 0) > 0,
      "top %r bottom %r" % (mr.get("firstTopRadius"), mr.get("lastBottomRadius")))

# ── 10. the inspector sash must not sit on the chat's scrollbar ─────────────────────────────
# The transcript's scrollbar lives in the last ~10px INSIDE the pane. The generic .sash is 6px wide
# with margin:0 -3px, so with the inspector open its box started 3px early and covered the thumb: a
# drag there resized the panel instead of scrolling (owner 2026-11-10: "you can't grab the scroll
# thingy in the chat, it only allows you to click and expand the right hand side"). Asserted by hit
# test at every scrollbar pixel, because that is the interaction - not by the sash's own box.
TALL = render([("You\n", ["user_hdr"])]) + "".join(
    render([("line %d long enough to force a vertical scrollbar in the pane\n" % i,
             ["asst_body"])]) for i in range(60))
sdoc = B.shell_doc(chrome={"chats": [{"id": "a1", "title": "T", "msgs": 1, "project": "",
                                      "running": False, "selected": True}],
                           "current": "a1", "busy": False, "html": TALL,
                           "project": None, "model": "m", "server": "s", "version": "t",
                           "ctx_pct": 10, "ctx_used": 100, "ctx_window": 1000, "ctx_text": "",
                           "msgs": 1, "status": "", "speed": "", "tps": "", "ttft": "",
                           "thinking": "Default", "temperature": "0.7", "studio": "off",
                           "prompt_on": True, "tools": [], "tools_off": False,
                           "attachments": [], "mcp": [], "search_hits": [], "search_note": "",
                           "search_q": "", "ui_font_size": 15, "chat_font_size": 16,
                           "sidebar_collapsed": True, "panel_open": True, "panel_width": 284,
                           "panel_tab": "files", "panel_files": [], "panel_shell": [],
                           "panel_revertable": 0, "ctx_segments": None},
                   transcript=TALL)
sr = B.run_html(sdoc, r"""
  const tr = document.getElementById('transcript');
  const r = tr.getBoundingClientRect();
  const y = Math.round(r.top + r.height * 0.5);
  const right = Math.round(r.right);
  const sbw = tr.offsetWidth - tr.clientWidth;
  const who = x => { const e = document.elementFromPoint(x, y);
                     return e ? (e.id || (typeof e.className === 'string' && e.className.trim()
                              ? e.className.trim().split(/\s+/)[0] : e.tagName)) : null; };
  const scrollbar = [], sash = [];
  for (let dx = 1; dx <= sbw; dx++) scrollbar.push(who(right - dx));
  for (const x of [right + 1, right + 3, right + 5]) sash.push(who(x));
  return {sbw, scrollbar, sash,
          stolen: scrollbar.filter(h => h === 'panelSash').length,
          stillGrabbable: sash.includes('panelSash')};
""")
print("\n=== 10. the scrollbar is still the chat's, with the inspector open ===")
check("the pane really does scroll", (sr.get("sbw") or 0) > 0,
      "scrollbar width %r - a fixture that cannot scroll proves nothing" % sr.get("sbw"))
check("no scrollbar pixel belongs to the sash", sr.get("stolen") == 0,
      "hits: %s" % (sr.get("scrollbar") or [])[:12])
check("the sash is still grabbable just inside the panel", sr.get("stillGrabbable") is True,
      "hits right of the pane: %s - if this is False the 'fix' broke resizing" % (sr.get("sash")))

# ══ 11. a multi-line message is NOT double-spaced ═══════════════════════════════
# Owner 2026-11-15: pasting a terminal block into the composer looks fine, but once sent every line
# has a blank line under it. The stored text was read first and has SINGLE newlines with no trailing
# whitespace, so nothing is inserted on the way in - the renderer emits one .body block per source
# line and `> *` gave each block 5.46px top AND bottom padding, so every interior line boundary cost
# ~11px of pure space. Measured on the owner's own paste: 164px for 5 blocks before, 131px after,
# against 112px for the same text in a single block.
#
# Asserting PAINTED padding per block, not a total: a total could be hit by shrinking line-height or
# by deleting the bubble's inset, and both of those are wrong. The contract is specifically "no
# padding where two text blocks meet, padding kept on the outside".
PASTE = "shuhdonk@ai-server:~$ sudo docker run --rm \\\n" \
        "  -v /workspace/radiance/fleet:/cfg:ro \\\n" \
        "  -v /workspace/radiance/models:/models:ro \\\n" \
        "  radiance:2.0.0-pinned --config /cfg/iqr.yaml --check"
PBLANK = PASTE + "\n\nshuhdonk@ai-server:~$"
PBODY = "".join([render(user_turn("You", PASTE)),
                 render(user_turn("You", PBLANK)),
                 render(user_turn("You", "single line message"))]).replace("\n", "")
pdoc = B.shell_doc(chrome={"chats": [{"id": "a1", "title": "T", "msgs": 3, "project": "",
                                      "running": False, "selected": True}],
                           "current": "a1", "busy": False, "html": PBODY,
                           "project": None, "model": "m", "server": "s", "version": "t",
                           "ctx_pct": 10, "ctx_used": 100, "ctx_window": 1000, "ctx_text": "",
                           "msgs": 3, "status": "", "speed": "", "tps": "", "ttft": "",
                           "thinking": "Default", "temperature": "0.7", "studio": "off",
                           "prompt_on": True, "tools": [], "tools_off": False,
                           "attachments": [], "mcp": [], "search_hits": [], "search_note": "",
                           "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
                           "sidebar_collapsed": False, "panel_open": False},
                   transcript=PBODY)
pr = B.run_html(pdoc, r"""
  const tr = document.getElementById("transcript");
  const users = [...tr.querySelectorAll(".turn.user")];
  const px = (v) => Math.round(parseFloat(v) || 0);
  const turns = users.map(u => {
    const kids = [...u.children];
    const bodies = kids.filter(e => e.classList.contains("body"));
    const blanks = kids.filter(e => e.classList.contains("blank"));
    const pads = bodies.map(e => {
      const cs = getComputedStyle(e);
      return {pt: px(cs.paddingTop), pb: px(cs.paddingBottom),
              h: Math.round(e.getBoundingClientRect().height)};
    });
    const gaps = [];
    for (let i = 1; i < bodies.length; i++) {
      gaps.push(Math.round(bodies[i].getBoundingClientRect().top -
                           bodies[i-1].getBoundingClientRect().bottom));
    }
    const total = Math.round(u.getBoundingClientRect().height);
    const lh = parseFloat(getComputedStyle(bodies[0]).lineHeight) || 0;
    return {bodyCount: bodies.length, blankCount: blanks.length, pads, gaps, total,
            lh: Math.round(lh), expectedTight: Math.round(bodies.length * lh)};
  });
  return {turns};
""")
pturns = pr.get("turns") or []
print("\n=== 11. a multi-line message is not double-spaced ===")
check("three user turns rendered", len(pturns) == 3, pr)
if len(pturns) == 3:
    t0, t1, t2 = pturns
    print("   4-line paste: %s" % t0)
    print("   paste+blank : %s" % t1)
    print("   single line : %s" % t2)
    # The fixture must actually be multi-line, or every check below is vacuous.
    check("*** the paste really became 4 separate body blocks ***", t0["bodyCount"] == 4,
          "got %d - if this is 1 the renderer stopped splitting lines and the rest proves nothing"
          % t0["bodyCount"])
    interior = t0["pads"][1:-1]
    check("interior blocks carry NO top padding (the reported gap)",
          all(p["pt"] == 0 for p in interior), t0["pads"])
    check("interior blocks carry NO bottom padding", all(p["pb"] == 0 for p in interior),
          t0["pads"])
    check("the run's FIRST block keeps its top inset", t0["pads"][0]["pt"] > 0, t0["pads"])
    check("the run's LAST block keeps its bottom inset", t0["pads"][-1]["pb"] > 0, t0["pads"])
    check("consecutive lines sit at line-height, with no space between boxes",
          all(g == 0 for g in t0["gaps"]), t0["gaps"])
    check("4 lines measure ~4 line-heights, not 4 padded boxes",
          t0["total"] <= t0["expectedTight"] + 34,
          "turn %s px vs %s px of text (4 padded boxes would be ~%d)"
          % (t0["total"], t0["expectedTight"], 4 * 33))
    # A real blank line must still separate - otherwise the fix just flattened everything.
    check("a real blank line still separates", t1["blankCount"] >= 1,
          "blanks=%d" % t1["blankCount"])
    blank_gap = max(t1["gaps"]) if t1["gaps"] else 0
    check("and the gap at the blank is a full line, not zero", blank_gap >= t1["lh"],
          "gaps=%s lh=%s" % (t1["gaps"], t1["lh"]))
    check("a single-line message is unaffected", t2["bodyCount"] == 1 and
          t2["pads"][0]["pt"] > 0 and t2["pads"][0]["pb"] > 0, t2)
print("   __dpErrors:", pr.get("__dpErrors"))
check("the page raised no JS errors", not (pr.get("__dpErrors") or []),
      (pr.get("__dpErrors") or [])[:2])

print("\n=== 12. the bubble SHRINK-WRAPS and grows leftward to the cap ===")
# Owner 2026-11-16: "when it is a short message the message should be to the right in a small
# bubble; as the message gets longer the bubble grows to the left up to the max size, then wraps.
# Right now all messages are in a big bubble." A block box fills its column whatever the content,
# so "its done" measured the SAME 567px as a 400-word message - the complaint was exact. The fix is
# width:fit-content on .turn.user. Asserted as a CURVE rather than one before/after, because the
# requirement has three parts (small when short, grows leftward, caps then wraps) and any one of
# them can regress while a single measurement still looks fine.
GROW = ["its done",
        " ".join("word%d" % i for i in range(6)),
        " ".join("word%d" % i for i in range(12)),
        " ".join("word%d" % i for i in range(25)),
        " ".join("word%d" % i for i in range(400))]
GBODY = "".join(render(user_turn("You", t)) for t in GROW).replace("\n", "")


def chrome_of(body, n):
    return {"chats": [{"id": "a1", "title": "T", "msgs": n, "project": "",
                       "running": False, "selected": True}],
            "current": "a1", "busy": False, "html": body, "project": None, "model": "m",
            "server": "s", "version": "t", "ctx_pct": 10, "ctx_used": 100,
            "ctx_window": 1000, "ctx_text": "", "msgs": n, "status": "", "speed": "",
            "tps": "", "ttft": "", "thinking": "Default", "temperature": "0.7",
            "studio": "off", "prompt_on": True, "tools": [], "tools_off": False,
            "attachments": [], "mcp": [], "search_hits": [], "search_note": "",
            "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
            "sidebar_collapsed": False, "panel_open": False}


gdoc = B.shell_doc(chrome=chrome_of(GBODY, len(GROW)), transcript=GBODY)
gr = B.run_html(gdoc, r"""
  const tr = document.getElementById("transcript");
  const cs = getComputedStyle(tr);
  const padL = parseFloat(cs.paddingLeft) || 0, padR = parseFloat(cs.paddingRight) || 0;
  const box = tr.getBoundingClientRect();
  const contentL = box.left + padL, contentR = box.right - padR;
  const turns = [...tr.querySelectorAll(".turn.user")].map(u => {
    const b = u.querySelector(".body");
    const r = b.getBoundingClientRect();
    /* Line boxes counted with a Range: getClientRects() on a BLOCK returns one rect for the
       whole element, which is what made an earlier probe report "1 line" for a 400-word
       message. A Set of distinct tops is the real line count. */
    const rng = document.createRange();
    rng.selectNodeContents(b);
    const tops = new Set([...rng.getClientRects()].map(x => Math.round(x.top)));
    return {words: (b.textContent || "").trim().split(/\s+/).length,
            bubbleW: Math.round(r.width),
            leftInset: Math.round(r.left - contentL),
            rightGap: Math.round(contentR - r.right),
            lines: tops.size};
  });
  return {contentW: Math.round(contentR - contentL), turns,
          turnDisplay: getComputedStyle(tr.querySelector(".turn.user")).width};
""")
gturns = gr.get("turns") or []
# The cap is the owner's preference and has moved three times in two days, so it is PARSED from the
# stylesheet here rather than hardcoded: the test then proves the painted bubble matches whatever the
# source says, and a legitimate nudge of the number cannot make this suite lie in either direction.
_bui = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")
_brule = _bui[_bui.find(".transcript .turn.user{"):_bui.find("}", _bui.find(".transcript .turn.user{"))]
BUBBLE_PCT = float(re.search(r"max-width:\s*([\d.]+)%", _brule).group(1)) / 100.0
print("   cap parsed from stylesheet: %.0f%%" % (BUBBLE_PCT * 100))
print("   contentW=%s  turns=%s" % (gr.get("contentW"), gturns))
check("*** all five messages rendered (else the curve below is vacuous) ***",
      len(gturns) == len(GROW), gr)
if len(gturns) == len(GROW):
    ws = [t["bubbleW"] for t in gturns]
    cap = gr["contentW"] * BUBBLE_PCT
    check("the shortest message is a SMALL bubble, not a full-width bar",
          ws[0] < cap * 0.45, (ws[0], round(cap)))
    check("and it is far narrower than the longest", ws[-1] > ws[0] * 2, (ws[0], ws[-1]))
    check("width grows monotonically with message length",
          all(b >= a - 1 for a, b in zip(ws, ws[1:])), ws)
    check("never exceeds the cap from the stylesheet",
          all(w <= cap + 2 for w in ws), (ws, round(cap)))
    check("the RIGHT edge stays pinned at every width (it grows LEFT, per the request)",
          len(set(t["rightGap"] for t in gturns)) <= 1, [t["rightGap"] for t in gturns])
    check("the LEFT inset shrinks as the message grows",
          [t["leftInset"] for t in gturns] == sorted([t["leftInset"] for t in gturns], reverse=True),
          [t["leftInset"] for t in gturns])
    check("a message past the cap WRAPS rather than overflowing",
          gturns[-1]["lines"] > 5 and gturns[-1]["bubbleW"] <= cap + 2,
          (gturns[-1]["lines"], gturns[-1]["bubbleW"]))
    check("a short message does NOT wrap", gturns[0]["lines"] == 1, gturns[0])

print("\n=== 13. the source really says fit-content (not just a lucky render) ===")
bui = _bui
bi = bui.find(".transcript .turn.user{")
brule = _brule
check("the user turn is width:fit-content", "width:fit-content" in brule, brule[:200])
check("and still right-aligned via margin-left:auto", "auto}" in brule or "auto;" in brule,
      brule[:200])

print("\nCHAT BUBBLES OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
