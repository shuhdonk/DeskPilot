# -*- coding: utf-8 -*-
r"""C7: the selection-quote popover (ports Quecto QuotePopover.svelte + lib/quote.ts).

⚠ C7 was originally specced as an "@ file-quote popover". That was WRONG - a guess from the
component name. QuotePopover.svelte is a SELECTION-quote popover (select text in a reply, get
"Quote (Q)" / "Copy"), and the full recursive Quecto git tree returns 0 hits for mention / AtSign /
FilePicker / autocomplete / suggestion: there is no @ file picker upstream at all. This suite tests
the real feature.

TWO HALVES IN ONE FILE, deliberately. The renderer half is pure Python and runs in well under a
second with no browser; it is executed BEFORE the chromium guard so a machine without chromium still
gets the renderer proof and then exits non-zero on a loud skip. Splitting them would only hide half
the proof behind the other half's dependency.

WHY THE RENDERER HALF DRIVES THE REAL PIPELINE. data-quote is emitted by transcript_html.py. If this
file hand-wrote `<div class="asst_body" data-quote="1">` fixtures, every browser check would pass
against its own fixture after the renderer stopped emitting the attribute - the vacuity defect this
project keeps getting bitten by. So markdown goes through the app's real MarkdownStream into a real
TranscriptBuffer and out through the real HtmlRenderer, exactly as test_renderer_parity.py drives it.

THE RULE THAT MATTERS MOST: only assistant-authored blocks are quotable. The user's own text carries
the "body" tag, tool drawers carry acc_*, reasoning carries reason_*. Quoting your own message back
at the model, or pasting a raw tool dump, both LOOK like the feature working and are pure noise -
so absence is asserted as hard as presence.
"""
import io
import pathlib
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
from transcript_html import HtmlRenderer, _QUOTABLE            # noqa: E402


class Sink:
    """The slice of DeskpilotApp that MarkdownStream actually touches (parity-test recipe)."""

    def __init__(self, widget):
        self.chat_text = widget
        self.settings = {}
        self._code_buttons = []
        self._link_marks = []

    def _add_code_button(self, *a, **k):
        return None

    def _register_link(self, *a, **k):
        return None


app.MarkdownStream._avail_chars = lambda self: 90   # deterministic width

MD = ("# Heading one\n\n"
      "Assistant prose with **bold**.\n\n"
      "```python\nprint('hi')\nfor i in range(3):\n    pass\n```\n\n"
      "> a quoted line\n> another\n\n"
      "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
      "- first\n- second\n\n")

buf = TranscriptBuffer()
for t in ("asst_body", "body", "h1", "h2", "h3", "code_block", "quote", "table_row",
          "table_hdr", "table_border", "dim", "note", "error", "marker", "managed",
          "reason_hdr", "reason_body", "user_hdr", "asst_hdr", "inline_code", "bold"):
    buf.tag_configure(t, foreground="#CCCCCC")
sink = Sink(buf)
stream = app.MarkdownStream(sink)
# The fixture-seed trap: MarkdownStream.body_tag DEFAULTS to "body" and only the assistant paths
# set it to "asst_body" (deskpilot.py:13390 history replay, :13405 _begin_assistant_block). A
# fixture that omits this renders assistant markdown under the USER's tag, so it would prove the
# renderer quotable-tag logic against a shape production never produces.
stream.body_tag = "asst_body"
for i in range(0, len(MD), 7):          # feed in small pieces, like a live stream
    stream.feed(MD[i:i + 7])
stream.finish()

html = HtmlRenderer(buf.tag_map()).render(buf)

print("=== renderer: data-quote on assistant-authored blocks ===")
check("a heading carries it", '<h1 class="h1" data-quote="1">' in html,
      [l for l in html.split("\n") if "<h1" in l][:2])
check("assistant prose carries it", 'class="asst_body" data-quote="1"' in html,
      [l for l in html.split("\n") if "asst_body" in l][:2])
# The converse of the fixture-seed rule above: the same markdown streamed WITHOUT body_tag is the
# user's shape, and must NOT be quotable. Without this, "asst_body" could be passing by accident.
ub2 = TranscriptBuffer()
ub2.tag_configure("body", foreground="#CCCCCC")
ub2.tag_configure("asst_body", foreground="#CCCCCC")
sk2 = Sink(ub2)
m2 = app.MarkdownStream(sk2)          # body_tag left at its "body" default
m2.feed("Plain prose.\n\n")
m2.finish()
check("the same prose under the default body tag is NOT quotable",
      "data-quote" not in HtmlRenderer(ub2.tag_map()).render(ub2))
# Match the opening of the tag, not its closing bracket: C8 added data-lang to code blocks, so
# anything after data-quote is expected to vary. The claim under test is that the block CARRIES the
# attribute, not the order of the attributes that follow it.
check("a code block carries it", '<pre class="code_block" data-quote="1"' in html,
      [l for l in html.split("\n") if "code_block" in l][:1])
check("a blockquote carries it", "<blockquote data-quote=" in html)

print("\n=== renderer: NOT on anything the user did not hear the model say ===")
check("_QUOTABLE excludes the user's own tag", "body" not in _QUOTABLE, sorted(_QUOTABLE))
check("_QUOTABLE excludes tool drawers", not any(t.startswith("acc") for t in _QUOTABLE))
check("_QUOTABLE excludes reasoning", "reason_body" not in _QUOTABLE and
      "reason_hdr" not in _QUOTABLE)
check("_QUOTABLE excludes chrome", not ({"dim", "note", "error", "marker", "managed"}
                                        & set(_QUOTABLE)))
check("_QUOTABLE excludes tables", not ({"table_row", "table_hdr", "table_border"}
                                        & set(_QUOTABLE)),
      "a box-drawing grid quoted as text is unreadable")
# A user turn, rendered the way render_user_message does it, must not be quotable.
ub = TranscriptBuffer()
for t in ("user_hdr", "body"):
    ub.tag_configure(t, foreground="#CCCCCC")
ub.insert("1.0", "You\n", ("user_hdr",))
ub.insert("end", "my own words\n", ("body",))
uh = HtmlRenderer(ub.tag_map()).render(ub)
check("a user turn emits no data-quote", "data-quote" not in uh, uh[:400])

print("\n=== the popover's own logic, evaluated in the real shell ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the popover's behaviour is UNVERIFIED (the renderer half above")
    print("*** still ran). Install the Playwright MCP browser and re-run. ***")
    print("QUOTE RENDER OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1)


def doc(transcript):
    return B.shell_doc(chrome={"html": transcript, "chats": [], "current": None,
                               "busy": False, "project": None, "model": "m",
                               "server": "s", "version": "test", "ctx_pct": 0,
                               "ctx_used": 0, "ctx_window": 1000, "ctx_text": "",
                               "msgs": 0, "status": "", "speed": "", "tps": "",
                               "ttft": "", "thinking": "Default", "temperature": "0.7",
                               "studio": "off", "prompt_on": True, "tools": [],
                               "tools_off": False, "attachments": [], "mcp": [],
                               "search_hits": [], "search_note": "", "search_q": "",
                               "ui_font_size": 13, "chat_font_size": 13,
                               "sidebar_collapsed": False, "panel_open": False},
                       transcript=transcript)


r = B.run_html(doc(html), r"""
  const out = {};
  const $ = (i) => document.getElementById(i);
  /* Bare identifiers, NOT window.qpop: a top-level `const` in a classic script lands in the
     global LEXICAL environment and is never a property of the global object, so window.qpop is
     undefined even though qpop resolves. Only `function` declarations attach to window. */
  const tr = $("transcript");
  const sel = window.getSelection();
  /* Descend to the first TEXT node: the renderer wraps a coloured run in a <span>, so
     el.firstChild can be an ELEMENT, and setStart(element, 5) then means "child index 5" -
     an IndexSizeError, not a selection. Offsets must be inside the text node. */
  const textNode = (el) => {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    return w.nextNode();
  };
  const range = (el, a, b) => { const n = textNode(el), r = document.createRange();
                                const max = n ? n.length : 0;
                                r.setStart(n, Math.min(a, max));
                                r.setEnd(n, Math.min(b, max)); return r; };
  const fire = () => document.dispatchEvent(new Event("selectionchange"));
  const hidden = () => qpop.classList.contains("hidden");

  out.popoverExists = !!qpop;
  out.attachedToBody = qpop.parentElement === document.body;   // fixed + transformed ancestor trap
  out.hiddenAtBoot = hidden();

  const asst = tr.querySelector('.asst_body[data-quote]');
  const user = null;                       // no user turn in this transcript
  out.hasAsst = !!asst;

  // 1. a selection inside ONE quotable block opens it
  /* Scroll the block into view first. The transcript autoscrolls to the bottom on paint, so with a
     long enough pane the first assistant block sits ABOVE the fold - and a real user can only
     select text they can see. Selecting off-screen text is a separate case, tested below. */
  asst.scrollIntoView({block: "center"});
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 5)); fire();
  out.opensInside = !hidden();
  out.holderIsTheBlock = (quoteHolder() === asst);
  out.positioned = !!qpop.style.left && !!qpop.style.top;
  const rect = qpop.getBoundingClientRect();
  /* Report the numbers, not just a boolean: a clamp failure is geometry, and "got False" tells
     the next reader nothing about which edge moved. */
  out.vp = {iw: window.innerWidth, ih: window.innerHeight,
            left: Math.round(rect.left), top: Math.round(rect.top),
            right: Math.round(rect.right), bottom: Math.round(rect.bottom),
            w: qpop.offsetWidth, h: qpop.offsetHeight};
  out.insideViewport = rect.left >= 0 && rect.top >= 0
                    && rect.right <= window.innerWidth + 1
                    && rect.bottom <= window.innerHeight + 1;

  /* 12 (moved UP here, from after check 11). The code-block copy label must not be draggable into
     a quote. It has to run BEFORE check 11, which calls setTranscript() and wipes the pane -
     querying .copy afterwards finds nothing and reports a present feature as missing. */
  const cp = tr.querySelector(".copy");
  out.copyLabelUnselectable = cp
      ? getComputedStyle(cp).userSelect : "no copy button in the transcript";

  /* 1b. text scrolled out of view gets NO popover. Without this the popover is placed at the
     selection's rect, which is off-screen: present, invisible, and clickable by accident. */
  asst.scrollIntoView({block: "start"});
  tr.scrollTop = tr.scrollHeight;          // push the block above the fold
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 5));
  document.dispatchEvent(new Event("selectionchange"));
  const sr = document.getSelection().getRangeAt(0).getBoundingClientRect();
  out.offScreenSetup = sr.bottom < 0;      // the fixture really did move it out of view
  out.hiddenWhenScrolledOut = hidden();
  asst.scrollIntoView({block: "center"});  // back to a usable state for the checks below
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 5)); fire();

  // 2. a selection spanning TWO blocks is refused (Quecto's holder() rule)
  const h = tr.querySelector('h1[data-quote]');
  const r2 = document.createRange();
  r2.setStart(textNode(h), 0); r2.setEnd(textNode(asst), 3);
  sel.removeAllRanges(); sel.addRange(r2); fire();
  out.spansTwoBlocksRefused = hidden() && quoteHolder() === null;

  // 3. a selection in a non-quotable block is refused
  const tbl = tr.querySelector('pre.mdtable') || tr.querySelector('table');
  if (tbl) {
    const node = tbl.querySelector ? (tbl.querySelector('span') || tbl) : tbl;
    const rr = document.createRange(); rr.selectNodeContents(node);
    sel.removeAllRanges(); sel.addRange(rr); fire();
    out.tableRefused = hidden();
  } else { out.tableRefused = "no table emitted"; }

  // 4. Q quotes it
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 6)); fire();
  document.body.focus();
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "q", bubbles: true}));
  out.quotedByQ = quotes.length === 1;
  out.quoteText = (quotes[0] || "");
  out.chipShown = !$("qchips").classList.contains("hidden");
  out.chipCount = $("qchips").querySelectorAll(".qchip").length;
  out.popoverClosedAfterQuote = hidden();
  out.selectionCleared = sel.isCollapsed;

  // 5. Q while focus is in a field must NOT quote (never steal a keystroke)
  /* Dispatched ON the textarea, not on document: e.target is whatever the event is dispatched
     on, so firing at document would make target=document and the guard would pass vacuously. */
  const before = quotes.length;
  const ta = $("text"); ta.focus();
  ta.dispatchEvent(new KeyboardEvent("keydown", {key: "q", bubbles: true}));
  out.qIgnoredInField = quotes.length === before;

  // 6. Escape dismisses and drops the selection
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 4)); fire();
  const wasOpen = !hidden();
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
  out.escapeDismissed = wasOpen && hidden() && sel.isCollapsed;

  // 7. the copy button goes through the bridge, like the code-block copy
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 4)); fire();
  window.__calls = window.__calls || [];
  qpop.querySelector(".qc").click();
  out.copyViaBridge = (window.__calls || []).filter(c => c[0] === "copy_text").length === 1;

  // 8. withQuotes is quote.ts's withQuotes(): block per quote, then the text.
  /* Return the RAW strings and compare in Python. Comparing inside JS and returning a boolean made
     every failure print "got False" with no way to see what was actually produced. */
  out.wqMultiLine = withQuotes(["a\nb"], "note");
  out.wqBlankLines = withQuotes(["a\n\nb"], "");
  out.wqQuoteOnly = withQuotes(["q"], "");
  out.wqTextOnly = withQuotes([], "hi");
  out.wqEmpty = withQuotes([], "");

  // 9. sending a quote with NO typed text still sends (the guard is on the result)
  quotes.length = 0;
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 7)); fire();
  qpop.querySelector(".qq").click();
  $("text").value = "";
  window.__calls = [];
  doSend();
  const sent = (window.__calls || []).filter(c => c[0] === "send");
  out.quoteOnlySends = sent.length === 1;
  out.sentIsBlockquote = sent.length === 1 && sent[0][1][0].startsWith("> ");
  out.trayCleared = quotes.length === 0 && $("qchips").classList.contains("hidden");

  // 10. nothing typed and nothing quoted must NOT send
  window.__calls = [];
  doSend();
  out.emptySendBlocked = (window.__calls || []).filter(c => c[0] === "send").length === 0;

  /* 11. a re-render cannot leave the popover anchored to a dead node.

     v1.2.94 changed the shape of this: with a live selection the push is HELD, so nothing is
     re-rendered and the anchor stays connected. Both branches must be safe, and they are
     different guarantees - so assert the branch that actually ran rather than quietly accepting
     whichever one the code happens to produce:
       painted -> the popover must be hidden (the original v1.2.55 guarantee)
       held    -> the DOM was untouched, so the anchor must still be in the document
     Hiding the popover on the held path would be WRONG: nothing changed on screen, so a popover
     vanishing there is a popover disappearing for no visible reason mid-interaction. */
  sel.removeAllRanges(); sel.addRange(range(asst, 0, 4)); fire();
  const opened = !hidden();
  setTranscript("<p>replaced</p>");
  out.rerenderOpened = opened;
  out.rerenderBranch = hidden() ? "painted-and-hidden" : "held-anchor-live";
  out.rerenderSafe = opened && (hidden() || tr.contains(asst));
  out.rerenderAnchorConnected = tr.contains(asst);

  /* 11b. the flush path is where the node actually dies: release the selection, the held frame
     paints, and only THEN must the popover be gone. This is the case the original check was
     really protecting, expressed against the code that now exists.

     ⚠ assert_js is wrapped in a NON-async function by _browser.run_html, so a top-level `await`
     here is a SyntaxError whose symptom is the misleading "result div holds no payload". Return a
     Promise and let the harness resolve it. */
  sel.removeAllRanges();
  fire();
  return new Promise((res) => setTimeout(() => {
    out.flushHidesPopover = hidden();
    out.flushPainted = tr.textContent.includes("replaced");
    out.flushAnchorDead = !tr.contains(asst);
    res(out);
  }, 60));
""")

print("\n=== browser: the popover ===")
for k, want, why in [
    ("popoverExists", True, "the popover must exist"),
    ("attachedToBody", True, "appended to <body>: a transformed ancestor would silently become "
                             "the containing block of a position:fixed element"),
    ("hiddenAtBoot", True, "it must not be visible before a selection"),
    ("hasAsst", True, "the real renderer must emit a quotable assistant block"),
    ("opensInside", True, "a selection inside one [data-quote] opens it"),
    ("holderIsTheBlock", True, "quoteHolder() returns that block"),
    ("positioned", True, "left/top are set from the selection rect"),
    ("insideViewport", True, "it is clamped into the viewport"),
    ("offScreenSetup", True, "the fixture scrolled the block above the fold"),
    ("hiddenWhenScrolledOut", True, "off-screen text gets no invisible-but-present popover"),
    ("spansTwoBlocksRefused", True, "a selection crossing two blocks is refused"),
    ("tableRefused", True, "a table is not quotable"),
    ("quotedByQ", True, "Q adds the selection as a quote"),
    ("chipShown", True, "the tray shows a chip"),
    ("chipCount", 1, "exactly one chip"),
    ("popoverClosedAfterQuote", True, "quoting closes the popover"),
    ("selectionCleared", True, "quoting clears the selection"),
    ("qIgnoredInField", True, "Q in a field is not stolen from the user"),
    ("escapeDismissed", True, "Escape drops the selection and hides it"),
    ("copyViaBridge", True, "Copy uses the bridge, not navigator.clipboard"),
    ("wqMultiLine", "> a\n> b\n\nnote", "quote.ts withQuotes() parity"),
    ("wqBlankLines", "> a\n>\n> b", "blank lines stay blockquoted"),
    ("wqQuoteOnly", "> q", "a quote can be sent with no text"),
    ("wqTextOnly", "hi", "text alone is untouched"),
    ("wqEmpty", "", "nothing in, nothing out"),
    ("quoteOnlySends", True, "quote + no text sends"),
    ("sentIsBlockquote", True, "it travels as a markdown blockquote"),
    ("trayCleared", True, "the tray empties after send"),
    ("emptySendBlocked", True, "an empty message is still blocked"),
    ("rerenderOpened", True, "the popover must open on a valid selection"),
    ("rerenderSafe", True, "a re-render cannot leave it anchored to a dead node: either it "
     "painted and hid the popover, or it was held and the anchor is still connected"),
    ("rerenderBranch", "held-anchor-live", "with a live selection v1.2.94 holds the push, so "
     "this case must take the held branch - if it says painted-and-hidden the hold is not "
     "firing and the selection bug is back"),
    ("flushPainted", True, "releasing the selection must paint the frame that was held"),
    ("flushHidesPopover", True, "the flush replaces the DOM, so the popover must go with it"),
    ("flushAnchorDead", True, "the fixture must actually invalidate the anchor, or flushHidesPopover "
     "passes because nothing ever died (vacuous)"),
    ("copyLabelUnselectable", "none", 'the "copy" label must not enter a selection'),
]:
    check(k, r.get(k) == want, "got %r  (%s)" % (r.get(k), why))

check("the quote is the selected text", r.get("quoteText", "").strip() != "",
      repr(r.get("quoteText")))
print("   geometry: %s" % r.get("vp"))
errs = [e for e in (r.get("__dpErrors") or [])]
check("no page errors", not errs, errs[:4])

print("\nQUOTE (C7) OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
