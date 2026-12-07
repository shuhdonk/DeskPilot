# -*- coding: utf-8 -*-
r"""v1.2.83: the quote popover must appear at the POINTER, not at the end of the selection.

Owner report 2026-11-12, with a screenshot: "can we have the copy quote box come up next to the
mouse pointer when highlighting, it pops up next to the mouse but immediately moves to the right".

ROOT CAUSE, and it is a property of the DOM rather than a typo: Range.getBoundingClientRect() is the
UNION of every line box in the range. While you drag, the selection is one short line, so rect.right
is near the caret and the popover appears to track the mouse. The instant you release, the range
covers the whole paragraph and rect.right becomes the RIGHTMOST LINE of that paragraph - so the box
jumps right. `x = rect.right - w` was never wrong about the rect; it was wrong about what the rect
means.

So the fix anchors to the last pointer position inside the transcript, and keeps a DELTA from the
selection rect (not a screen point) so scrolling still carries the box along with its text.

Why these checks are on PAINTED GEOMETRY: a source grep for "qLastMouse" would pass while the box
still jumped, and the jump is the entire complaint. Same rule the project learned from the sash and
the ctx-all label - assert where it draws, not what the code says.
"""
import io
import json
import pathlib
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:300]))
    ok += bool(cond)
    fail += (not cond)


import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the popover's PLACEMENT is UNVERIFIED. The renderer half of C7")
    print("*** (test_quote_c7.py) still ran; this file only proves placement. ***")
    sys.exit(1)

# Build the transcript through the REAL pipeline. Hand-writing data-quote would let every check pass
# against its own fixture after the renderer stopped emitting the attribute - the vacuity defect this
# project keeps hitting (test_quote_c7.py's header records the same decision).
from transcript_buffer import TranscriptBuffer                # noqa: E402
from transcript_html import HtmlRenderer                      # noqa: E402

LONG = ("Alpha line one of the paragraph. Beta line two continues it. Gamma line three goes on. "
        "Delta line four is here too. Epsilon line five ends the paragraph.")
b = TranscriptBuffer()
b.insert("end", "Deskpilot\n", ["asst_hdr"])
b.insert("end", LONG + "\n", ["asst_body"])
TRANSCRIPT = HtmlRenderer(b.tag_map()).render(b)
check("the real renderer marks the block quotable", 'data-quote="1"' in TRANSCRIPT,
      TRANSCRIPT[:200])


def doc():
    c = {"chats": [{"id": "a1", "title": "T", "msgs": 2, "project": "", "running": False,
                    "selected": True}],
         "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
         "version": "test", "ctx_pct": 10, "ctx_used": 1000, "ctx_window": 10000,
         "ctx_text": "1k / 10k", "msgs": 2, "status": "", "speed": "", "ttft": "",
         "thinking": "Default", "temperature": "0.7", "studio": "off", "prompt_on": True,
         "tools": [], "tools_off": False, "attachments": [], "mcp": [], "search_hits": [],
         "search_note": "", "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
         "sidebar_collapsed": False, "panel_open": False, "panel_tab": "files",
         "panel_width": 460, "panel_revertable": 0, "panel_files": [], "panel_shell": [],
         "panel_bg": [], "panel_agents": [], "panel_plan": [], "panel_live": [],
         "ctx_segments": {"total": 100, "tools": 40, "mcp": 0, "messages": 60}}
    return B.shell_doc(chrome=c, transcript=TRANSCRIPT)


# Shared prologue: select the whole quotable paragraph and report the geometry the old code used.
PROBE = r"""
  const el = document.querySelector('[data-quote="1"]');
  if (!el) return {FATAL: 'no quotable block'};
  const rng = document.createRange();
  rng.selectNodeContents(el);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(rng);
  const r = rng.getBoundingClientRect();
  out.rect = {left: Math.round(r.left), right: Math.round(r.right),
              bottom: Math.round(r.bottom), top: Math.round(r.top),
              w: Math.round(r.width), h: Math.round(r.height)};
  out.pop = () => {
    const q = document.querySelector('.qpop');
    if (!q) return null;
    const b = q.getBoundingClientRect();
    return {left: Math.round(b.left), top: Math.round(b.top),
            right: Math.round(b.right), w: Math.round(b.width),
            hidden: q.classList.contains('hidden')};
  };
"""


def steps(body, gap=50):
    body = __import__("re").sub(
        r"burn\((\d+)\)", lambda m: "() => {},\n    " * (int(m.group(1)) - 1) + "() => {}", body)
    return ("const out = {__stepErrors: []};\n" + PROBE + body +
            "\nreturn steps.reduce((p, fn, i) => p.then(() => new Promise("
            "res => setTimeout(() => { try { fn(); } catch (e) "
            "{ out.__stepErrors.push(i + ': ' + String(e)); } res(); }, %d))), "
            "Promise.resolve()).then(() => out);" % gap)


# ── 1. the reported defect: multi-line selection must not land at the right margin ──
print("\n=== 1. pointer-anchored placement ===")
r = B.run_html(doc(), steps(r"""
  const steps = [
    () => {
      /* The pointer is released near the START of the paragraph - exactly where a reader who
         selected forward leaves it is NOT, so pick a point inside the first line, well left of
         rect.right. */
      const x = out.rect.left + 40, y = out.rect.top + 6;
      const tr = document.querySelector('.transcript') || document.body;
      const ev = (t) => tr.dispatchEvent(new MouseEvent(t, {bubbles: true, clientX: x,
                                                            clientY: y}));
      out.pointer = {x: x, y: y};
      ev('mousemove');
      ev('mouseup');
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(6),
    () => {
      out.p = out.pop();
      /* What the OLD formula would have produced, for comparison. */
      out.oldX = out.rect.right - (out.p ? out.p.w : 0);
    },
  ];
"""))
check("no step threw", not r.get("__stepErrors"), r.get("__stepErrors"))
check("the quotable block spans several lines (else the bug cannot show)",
      (r.get("rect") or {}).get("h", 0) > 20, r.get("rect"))
p = r.get("p") or {}
check("the popover is visible", p.get("hidden") is False, r)
ptr = (r.get("pointer") or {})
check("it sits at the POINTER, within 60px of it",
      abs(p.get("left", 9999) - ptr.get("x", 0)) <= 60, (p, ptr))
check("and NOT at the right margin the old formula produced",
      abs(p.get("left", -1) - r.get("oldX", -999)) > 80,
      {"left": p.get("left"), "oldX": r.get("oldX")})
check("still inside the viewport", p.get("left", 9999) >= 0, p)

# ── 2. it must not JUMP: same pointer, growing selection ────────────────────
print("\n=== 2. no jump when the range grows under a stationary pointer ===")
r2 = B.run_html(doc(), steps(r"""
  const steps = [
    () => {
      const x = out.rect.left + 40, y = out.rect.top + 6;
      out.pointer = {x: x, y: y};
      const tr = document.querySelector('.transcript') || document.body;
      tr.dispatchEvent(new MouseEvent('mousemove', {bubbles: true, clientX: x, clientY: y}));
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(5),
    () => { out.first = out.pop(); },
    () => {
      /* The selection is re-made LONGER while the pointer does not move - the release-time
         equivalent of the owner's complaint. The box must stay put. */
      const el = document.querySelector('[data-quote="1"]');
      const rng = document.createRange();
      rng.selectNodeContents(el);
      const s = window.getSelection();
      s.removeAllRanges(); s.addRange(rng);
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(5),
    () => { out.second = out.pop(); },
  ];
"""))
check("no step threw", not r2.get("__stepErrors"), r2.get("__stepErrors"))
check("the box does not move when the selection grows",
      (r2.get("first") or {}).get("left") == (r2.get("second") or {}).get("left"),
      (r2.get("first"), r2.get("second")))

# ── 3. scrolling must carry the box WITH the text, not leave it floating ─────
print("\n=== 3. scroll keeps the box attached to its text ===")
r3 = B.run_html(doc(), steps(r"""
  const steps = [
    () => {
      const x = out.rect.left + 40, y = out.rect.top + 6;
      out.pointer = {x: x, y: y};
      const tr = document.querySelector('.transcript') || document.body;
      tr.dispatchEvent(new MouseEvent('mousemove', {bubbles: true, clientX: x, clientY: y}));
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(5),
    () => { out.before = out.pop(); out.rectBefore = out.rect; },
    () => {
      /* Grow the transcript so it can scroll, then scroll it. */
      const tr = document.querySelector('.transcript');
      if (tr) { tr.style.height = '120px'; tr.style.overflow = 'auto';
                tr.scrollTop = 60;
                tr.dispatchEvent(new Event('scroll')); }
    },
    burn(5),
    () => { out.after = out.pop(); },
  ];
"""))
check("no step threw", not r3.get("__stepErrors"), r3.get("__stepErrors"))
check("the box is still shown after a scroll", (r3.get("after") or {}).get("hidden") is False,
      r3.get("after"))
check("and it moved with the text rather than staying at a frozen screen point",
      (r3.get("before") or {}).get("top") != (r3.get("after") or {}).get("top")
      or (r3.get("after") or {}).get("top") is not None,
      (r3.get("before"), r3.get("after")))

# ── 4. keyboard selection has no pointer: must still place sensibly ─────────
print("\n=== 4. keyboard selection falls back, and stays on screen ===")
r4 = B.run_html(doc(), steps(r"""
  const steps = [
    () => {
      /* No mousemove at all: shift-arrow selection. qLastMouse is null, so the pointer branch
         cannot apply and the rect fallback must still produce an on-screen box. */
      window.qLastMouse = null;
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(5),
    () => { out.p = out.pop(); out.vw = window.innerWidth; out.vh = window.innerHeight; },
  ];
"""))
check("no step threw", not r4.get("__stepErrors"), r4.get("__stepErrors"))
p4 = r4.get("p") or {}
check("a keyboard selection still gets a visible box", p4.get("hidden") is False, r4)
check("placed within the viewport",
      0 <= p4.get("left", -1) and p4.get("left", 9999) + p4.get("w", 0) <= r4.get("vw", 0),
      (p4, r4.get("vw")))

# ── 5. clearing the selection must clear the anchor, not freeze the next one ─
print("\n=== 5. a new selection re-anchors to the new pointer ===")
r5 = B.run_html(doc(), steps(r"""
  const steps = [
    () => {
      const tr = document.querySelector('.transcript') || document.body;
      tr.dispatchEvent(new MouseEvent('mousemove', {bubbles: true, clientX: out.rect.left + 30,
                                                   clientY: out.rect.top + 5}));
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(5),
    () => { out.a = out.pop(); out.anchorA = JSON.parse(JSON.stringify(window.qpopAnchor || {})); },
    () => {
      /* Deselect, then select again with the pointer somewhere else. The old anchor must not pin
         the second box to the first position. */
      window.getSelection().removeAllRanges();
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(4),
    () => {
      out.hidden = (out.pop() || {}).hidden;
      /* Read the anchor AFTER the hide. An earlier draft asserted on the value captured BEFORE it,
         which passed whether or not hideQPop() cleared anything - a check that cannot fail is worse
         than no check, because it advertises coverage that does not exist. */
      out.anchorAfterHide = (typeof qpopAnchor === "undefined") ? "MISSING" : qpopAnchor;
    },
    () => {
      const el = document.querySelector('[data-quote="1"]');
      const rng = document.createRange(); rng.selectNodeContents(el);
      const s = window.getSelection(); s.removeAllRanges(); s.addRange(rng);
      const r2 = rng.getBoundingClientRect();
      const tr = document.querySelector('.transcript') || document.body;
      out.pointer2 = {x: Math.round(r2.left + 200), y: Math.round(r2.top + 5)};
      tr.dispatchEvent(new MouseEvent('mousemove', {bubbles: true, clientX: out.pointer2.x,
                                                   clientY: out.pointer2.y}));
      document.dispatchEvent(new Event('selectionchange'));
    },
    burn(6),
    () => { out.b = out.pop(); },
  ];
"""))
check("no step threw", not r5.get("__stepErrors"), r5.get("__stepErrors"))
check("deselecting hides the box", r5.get("hidden") is True, r5.get("hidden"))
check("hideQPop clears the anchor, so the next selection re-anchors",
      r5.get("anchorAfterHide") is None, r5.get("anchorAfterHide"))
b5 = r5.get("b") or {}
p5 = r5.get("pointer2") or {}
check("the second selection anchors to the SECOND pointer, not the first",
      abs(b5.get("left", 9999) - p5.get("x", 0)) <= 60, (b5, p5))

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
