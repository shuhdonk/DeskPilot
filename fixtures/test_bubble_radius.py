# -*- coding: utf-8 -*-
r"""v1.2.84: user bubbles must be rounded on all four corners unless a block follows them.

Owner screenshot 2026-11-12: "the boxes on my chats, they should look like the lower left one,
rounded ... some are rounded, some are square." Three messages, two square at the bottom, one
rounded - with no visible difference between them.

CAUSE, measured rather than guessed. The seam rule was

    .turn.user > :not(.user_hdr):not(.blank):not(:last-child){ border-bottom-left-radius:0; ... }

`:last-child` is about DOM position, not about whether another BUBBLE follows. A trailing `.blank`
inside the turn (the spacer the renderer emits between turns) made the body stop being last, so it
got square bottom corners underneath an INVISIBLE element. Only the final message in the transcript,
which has no spacer after it, stayed rounded - which is exactly the pattern in the screenshot.

The fix mirrors the top-squaring rule, which already keys off the next sibling: square a block's
bottom only when another bubble block actually follows it (`:has(+ ...)`).

WHY GEOMETRY AND NOT A GREP: the old selector is valid CSS and the source reads fine either way.
Only computed border-radius on the painted element distinguishes them - the same lesson the project
learned from the sash overlap and the ctx-all label.
"""
import io
import json
import re
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:300]))
    ok += bool(cond)
    fail += (not cond)


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")

print("=== 1. the source rule ===")
seam = re.search(r"\.transcript \.turn\.user > ([^{}]*)\{([^}]*border-bottom-left-radius[^}]*)\}",
                 UI)
check("the bottom-seam rule exists", seam is not None)
body = seam.group(1) if seam else ""
check("it keys on :has(+ ...), not :last-child",
      ":has(+" in body and ":not(:last-child)" not in body, body.strip()[:160])
check("and it still excludes the header and blanks",
      ".user_hdr" in body and ".blank" in body, body.strip()[:160])
check("no :last-child rule squares bubble bottoms anywhere else",
      not re.search(r"\.turn\.user[^{}]*:not\(:last-child\)[^{}]*\{[^}]*border-bottom-left-radius",
                    UI), "a stale :last-child seam rule survives")

print("\n=== 1b. the base radius must be symmetric (the 4px tail defect) ===")
# Second defect, same screenshot session. The base rule was
#     border-radius:14px 14px 4px 14px;
# which is NOT square - it is a 4px bottom-right "tail" - but at 14px neighbours it reads as one,
# and the owner saw exactly that: "the lower right is still not like the other 3 corners".
# Nothing in the file or its comments claimed the tail was wanted, and no test pinned the value.
base = re.search(r"\.transcript \.turn\.user > \*\{([^}]*)\}", UI)
check("the base bubble rule exists", base is not None)
brad = re.search(r"border-radius:\s*([^;]+)", base.group(1)) if base else None
check("it declares a border-radius", brad is not None)
if brad:
    # strip a trailing /* ... */ comment, then require ONE length for all four corners
    spec = re.sub(r"/\*.*?\*/", "", brad.group(1)).strip()
    parts = spec.split()
    check("the radius is ONE value, not a 4-corner shorthand with a tail",
          len(parts) == 1, "border-radius:%s" % spec)
    check("and that value is the 14px the design uses", parts and parts[0] == "14px", spec)

import _browser as B
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

if not B.browser_available():
    print("*** SKIP: no chromium - radius UNVERIFIED (source checks above still ran) ***")
    print("%d checks, %d failed" % (ok, fail))
    sys.exit(1 if fail else 0)

CH = {"chats": [{"id": "a1", "title": "T", "msgs": 3, "project": "", "running": False,
                 "selected": True}], "current": "a1", "busy": False, "project": None,
      "model": "m", "server": "s", "version": "t", "ctx_pct": 10, "ctx_used": 100,
      "ctx_window": 1000, "ctx_text": "1", "msgs": 3, "status": "", "speed": "", "ttft": "",
      "thinking": "Default", "temperature": "0.7", "studio": "off", "prompt_on": True,
      "tools": [], "tools_off": False, "attachments": [], "mcp": [], "search_hits": [],
      "search_note": "", "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
      "sidebar_collapsed": False, "panel_open": False, "panel_tab": "files", "panel_width": 460,
      "panel_revertable": 0, "panel_files": [], "panel_shell": [], "panel_bg": [],
      "panel_agents": [], "panel_plan": [], "panel_live": [],
      "ctx_segments": {"total": 1, "tools": 1, "mcp": 0, "messages": 1}}


def turn(blocks, trailing_blank=False):
    """One user turn, built through the REAL renderer."""
    b = TranscriptBuffer()
    b.insert("end", "You\n", ["user_hdr"])
    for t in blocks:
        b.insert("end", t + "\n", ["body"])
    if trailing_blank:
        b.insert("end", "\n", ["body"])
    return HtmlRenderer(b.tag_map()).render(b)


# The three shapes from the screenshot: a message followed by a spacer, a two-block message, and the
# last message in the transcript.
TR = (turn(["back on ,83"], trailing_blank=True) + "<div class='blank'></div>"
      + turn(["Still open: C5 per-message meta", "and acceptance for batches 7, 8, 9."])
      + "<div class='blank'></div>"
      + turn(["what is it exactly that needs to be done"], trailing_blank=True))

PROBE = r"""
  const out = {turns: [], has: CSS.supports('selector(:has(*))')};
  document.querySelectorAll('.turn.user').forEach((t, ti) => {
    out.turns.push({i: ti, kids: [...t.children].map(k => {
      const cs = getComputedStyle(k);
      const bb = k.getBoundingClientRect();
      return {cls: (k.className || k.tagName).slice(0, 10),
              TL: cs.borderTopLeftRadius, TR: cs.borderTopRightRadius,
              BR: cs.borderBottomRightRadius, BL: cs.borderBottomLeftRadius,
              bw: cs.borderBottomWidth, h: Math.round(bb.height)};
    })});
  });
  return out;
"""


def corners(k):
    return {n: k[n] for n in ("TL", "TR", "BR", "BL")}


def rounded(k):
    """All four corners equal AND none square.

    ⚠ This used to be `all(not startswith("0"))`, which is what let the second defect through:
    the base rule carried `border-radius:14px 14px 4px 14px`, so the bottom-right was a 4px
    "tail" - technically not square, visually one. The owner's invariant is not "no corner is
    zero", it is "all four corners MATCH", so equality is asserted here. A radius check that
    only looks for zero cannot see an asymmetric-but-nonzero corner at all.
    """
    vals = [str(k[n]) for n in ("TL", "TR", "BR", "BL")]
    return all(not v.startswith("0") for v in vals) and len(set(vals)) == 1


r = B.run_html(B.shell_doc(chrome=CH, transcript=TR), PROBE)
check("no JS errors", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:200])
check("the browser supports :has() (the fix depends on it)", r.get("has") is True, r.get("has"))
turns = r.get("turns") or []
check("three user bubbles rendered", len(turns) == 3, len(turns))

print("\n=== 2. the reported defect: a message followed by a spacer ===")
for ti, t in enumerate(turns):
    kids = [k for k in t["kids"] if k["cls"] != "user_hdr"]
    vis = [k for k in kids if k["h"] > 0]
    print("  turn %d: %d visible block(s) %s" % (ti, len(vis), [corners(k) for k in vis]))

t0 = [k for k in (turns[0]["kids"] if turns else []) if k["cls"] != "user_hdr"]
check("a SINGLE-block message is rounded on all four corners",
      len(t0) == 1 and rounded(t0[0]), t0)
check("the trailing spacer did NOT square its bottom (the reported bug)",
      len(t0) == 1 and not t0[0]["BR"].startswith("0")
      and not t0[0]["BL"].startswith("0"), t0)
# The owner's second screenshot, circled: bottom-right only. Asserted by name because
# `rounded()` alone would not have caught it while it only tested for zero.
check("bottom-right EQUALS the other three on a lone bubble (the circled corner)",
      len(t0) == 1 and t0[0]["BR"] == t0[0]["BL"] == t0[0]["TR"] == t0[0]["TL"],
      corners(t0[0]) if t0 else "no bubble")

print("\n=== 3. the seam must still work: two real blocks join, not gap ===")
t1 = [k for k in (turns[1]["kids"] if len(turns) > 1 else []) if k["cls"] != "user_hdr"]
check("a two-block message renders two blocks", len(t1) == 2, len(t1))
if len(t1) == 2:
    check("the FIRST block squares its bottom (they must look joined)",
          t1[0]["BR"].startswith("0") and t1[0]["BL"].startswith("0"), corners(t1[0]))
    # The second block must round its BOTTOM while keeping a SQUARE TOP - the top is the seam with
    # the block above it. Asserting rounded() on all four corners here was my own error: it demanded
    # the seam be broken, and the CSS was correct. Bottom corners only.
    check("the LAST block rounds its bottom corners",
          not t1[1]["BR"].startswith("0") and not t1[1]["BL"].startswith("0"), corners(t1[1]))
    check("while keeping a square TOP - the seam with the block above",
          t1[1]["TL"].startswith("0") and t1[1]["TR"].startswith("0"), corners(t1[1]))
    check("the seam removes the doubled border", t1[0]["bw"] in ("0px", "0"), t1[0]["bw"])

print("\n=== 4. the last message in the transcript ===")
t2 = [k for k in (turns[2]["kids"] if len(turns) > 2 else []) if k["cls"] != "user_hdr"]
check("the final message is fully rounded", len(t2) == 1 and rounded(t2[0]), t2)

print("\n=== 5. consistency: same shape, same corners ===")
# The whole complaint was that identical-looking messages rendered differently.
singles = []
for t in turns:
    kids = [k for k in t["kids"] if k["cls"] != "user_hdr"]
    if len(kids) == 1:
        singles.append(corners(kids[0]))
check("every single-block message has identical corners",
      len(singles) >= 2 and all(s == singles[0] for s in singles), singles)
check("and none of them is square at the bottom",
      all(not s["BR"].startswith("0") for s in singles), singles)
check("and every single-block bubble is symmetric on all four corners",
      singles and all(len(set(s.values())) == 1 for s in singles), singles)

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
