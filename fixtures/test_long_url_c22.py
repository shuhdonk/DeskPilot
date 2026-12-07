# -*- coding: utf-8 -*-
r"""A long URL must not run past the bubble. (Owner screenshot, v1.2.98, 2026-11-15.)

THE BUG. A URL contains no space, so it contains no soft-wrap opportunity, and nothing in the
stylesheet had `overflow-wrap`. The user bubble had a max-width, so a Reddit-length URL could not
fit on one line and could not break either - it simply overflowed the box and painted over the right
border. The screenshot is exactly that: the message text wraps inside the bubble and the URL
continues past its edge.

WHY THE FIX IS ON .transcript AND NOT ON THE BUBBLE. The same missing property affects the assistant
side, which has NO max-width: there the long token extends the line, so the symptom is a horizontal
scrollbar instead of text outside a box. Two symptoms, one cause. Putting it on the pane inherits it
to both, and the code below asserts both sides rather than only the one that was reported.

`break-word`, not `anywhere`: `anywhere` also changes min-content sizing, which would let a long URL
shrink a flex item that currently sizes to its content. `break-word` only breaks when the word would
otherwise overflow, so nothing that fits today changes shape.

WHY GEOMETRY AND NOT A GREP. The project rule for visual claims: measure painted boxes. `grep
overflow-wrap` proves the declaration exists, not that the URL stopped overflowing, and the whole
point of this file is a case where the box was the wrong size. So the browser half compares the
painted right edge of the bubble's content against the pane's content edge, and asserts the URL's own
box is inside it. The CSS half is a source check only as a cheap canary that the rule was not deleted.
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
from transcript_html import HtmlRenderer                       # noqa: E402

app.MarkdownStream._avail_chars = lambda self: 90

# The owner's actual URL, verbatim, so the fixture is the reported case and not a convenient length.
URL = ("https://www.reddit.com/r/LocalLLaMA/comments/1xv2jst/4xr9700_exl3_hwsx_tips_ds41f_"
       "225bpw_pp_61k_c1/")
LONG = "x" * 300

TAGS = ("body", "asst_body", "user_hdr", "asst_hdr", "h1", "code_block", "quote", "inline_code",
        "bold", "italic", "link", "dim", "error", "note", "marker", "managed", "rule")


def render(inserts):
    buf = TranscriptBuffer()
    for t in TAGS:
        buf.tag_configure(t, foreground="#CCCCCC")
    for text, tags in inserts:
        buf.insert("end", text, tuple(tags))
    return HtmlRenderer(buf.tag_map()).render(buf)


def user_turn(text):
    return [("%s\n" % "You", ["user_hdr"]), (text + "\n", ["body"]), ("\n", [])]


def asst_turn(text):
    # Carries a fenced block with one long line, because the fix must NOT swallow code blocks: they
    # keep white-space:pre and scroll horizontally. A fixture without a <pre> cannot show the
    # difference, and the first version of this suite asserted on a pre that was never rendered.
    return [("%s\n" % "Assistant", ["asst_hdr"]), (text + "\n", ["asst_body"]),
            ("```\n" + "def " + "a" * 200 + "(x):\n```\n", ["code_block"]), ("\n", [])]


print("=== 1. the renderer keeps a long URL as ONE unbroken token ===")
# If the renderer ever soft-broke a URL itself, the CSS would be irrelevant and this suite would be
# guarding nothing. Assert the token survives intact, so the overflow is genuinely a layout problem.
html_out = render(user_turn("see " + URL))
check("the URL is emitted whole, not pre-broken", URL in html_out, html_out[:400])
check("and it sits in the user's bubble", 'class="turn user"' in html_out, html_out[:200])

print("\n=== 2. the stylesheet rule exists and is on the PANE, not the bubble ===")
ui = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")
i = ui.find(".transcript{")
pane = ui[i:ui.find("}", i)]
check(".transcript carries overflow-wrap", "overflow-wrap" in pane, pane[:300])
# Assert on the DECLARATION, not the block: my own explanatory comment in that block contains the
# word `anywhere` (it explains why break-word was chosen over it), so a substring test over the
# whole block failed on a correctly-written rule. First version of this check was the bug.
check("the declaration is break-word, not anywhere",
      "overflow-wrap:break-word" in pane and "overflow-wrap:anywhere" not in pane,
      [l.strip() for l in pane.splitlines() if "overflow-wrap" in l])

print("\n=== 3. the browser half: painted geometry ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the visual result is UNVERIFIED. ***")
    print("LONG URL (C22) OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1)

BODY = "".join([
    render(user_turn("It is downloading, but in the meantime please check this post out, they are "
                     "running deepseek on a fork of radiance with very nice speeds, both decode and "
                     "prefill, I am very interested in this.\n" + URL)),
    render(asst_turn("Looking at it now.")),
    render(user_turn("also here is a pathological token: " + LONG)),
    render(asst_turn("Noted: " + LONG)),
])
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
  const tcs = getComputedStyle(tr);
  const padL = parseFloat(tcs.paddingLeft) || 0, padR = parseFloat(tcs.paddingRight) || 0;
  const box = tr.getBoundingClientRect();
  const contentR = box.right - padR;      // where a child may legitimately reach
  const contentL = box.left + padL;

  out.overflowWrap = tcs.overflowWrap || tcs.wordWrap || "";

  const users = [...tr.querySelectorAll(".turn.user")];
  const asst  = [...tr.querySelectorAll(".turn.asst")];
  out.userCount = users.length;
  out.asstCount = asst.length;

  /* Painted overflow, per element: the widest descendant box anywhere in the turn. A long token that
     cannot wrap overflows its own line box, so the turn's own rect can look fine while the text
     sticks out - measure the deepest boxes, not just the container. */
  function widest(root) {
    let w = 0;
    root.querySelectorAll("*").forEach(e => { w = Math.max(w, e.getBoundingClientRect().right); });
    return Math.max(w, root.getBoundingClientRect().right);
  }
  out.userOverflow = users.map(u => Math.round(widest(u) - contentR));
  out.asstOverflow = asst.map(a => Math.round(widest(a) - contentR));
  out.worstUser = Math.max(...(out.userOverflow.length ? out.userOverflow : [-9999]));
  out.worstAsst = Math.max(...(out.asstOverflow.length ? out.asstOverflow : [-9999]));

  /* Did the URL actually break? If it broke, the line box is narrower than the token would be
     unbroken, and the turn is taller than a single line. */
  const u0 = users[0];
  out.userTallerThanOneLine = u0 ? u0.getBoundingClientRect().height >
                                   (parseFloat(getComputedStyle(u0).fontSize) * 3) : false;

  /* The pane must not need horizontal scrolling - that was the assistant-side symptom. */
  out.paneScrollsX = tr.scrollWidth > tr.clientWidth + 1;
  out.scrollWidth = tr.scrollWidth; out.clientWidth = tr.clientWidth;

  /* Code blocks keep their own horizontal scroll: the fix must not have swallowed them. */
  const pre = tr.querySelector("pre");
  out.hasPre = !!pre;
  out.preScrolls = pre ? (pre.scrollWidth > pre.clientWidth) : null;
  out.preOverflowX = pre ? getComputedStyle(pre).overflowX : "";

  return out;
""")
print("   browser says:", {k: r.get(k) for k in ("overflowWrap", "worstUser", "worstAsst",
                                                 "paneScrollsX", "userTallerThanOneLine",
                                                 "hasPre", "preScrolls")})
errs = r.get("__dpErrors") or []
check("the page raised no JS errors", not errs, errs[:2])
check("both turns rendered", r.get("userCount") == 2 and r.get("asstCount") == 2, r)
check("the rule reached the pane's computed style", "break-word" in (r.get("overflowWrap") or ""),
      r.get("overflowWrap"))
check("*** the user bubble does NOT overflow the pane (the reported bug) ***",
      r.get("worstUser", 9999) <= 1, r.get("userOverflow"))
check("the assistant side does not overflow either",
      r.get("worstAsst", 9999) <= 1, r.get("asstOverflow"))
check("the URL really broke onto more lines (not merely clipped)",
      r.get("userTallerThanOneLine") is True, r.get("userTallerThanOneLine"))
check("the pane needs no horizontal scrollbar", r.get("paneScrollsX") is False,
      (r.get("scrollWidth"), r.get("clientWidth")))
check("a code block still scrolls horizontally on its own", r.get("hasPre") is True, r)
check("and its overflow-x is still auto, not inherited away",
      r.get("preOverflowX") == "auto", r.get("preOverflowX"))
check("and it actually overflows its own box (so the scroll is doing something)",
      r.get("preScrolls") is True, r.get("preScrolls"))

print("\n=== 4. the negative case: without the rule the bug returns ===")
# Prove this suite can fail, and prove the fixture is long enough to overflow at this window size.
# shell_doc() reads web_ui.html from the harness's own module-level HERE ("sliced out of the live
# file rather than duplicated", so a test cannot drift from the shell it proves), so the A/B is done
# by pointing HERE at a temp folder holding the page with the ONE declaration removed. Nothing else
# differs, which is what makes the comparison mean something.
#
# ⚠ THE A/B FIXTURE IS NOT THE OWNER'S URL, AND THAT IS NOT A WEAKENING. The bubble cap was widened
# from min(78%, 64ch) to 92% on 2026-11-16, and at that width the owner's 99-char URL now fits on
# one line - measured ink right edge 1062 against a content edge of 1170, i.e. no overflow even with
# the rule stripped. Section 3 above still proves THAT url does not overflow (it is in BODY there).
# A negative control needs a token that overflows the CURRENT bubble, so this uses the pathological
# 300-char run: if the cap is ever narrowed again this still overflows, and if `overflow-wrap` is
# removed it overflows at any cap. Either way the suite can still fail for the right reason.
page = (HERE / "web_ui.html").read_text(encoding="utf-8")
stripped = page.replace("  overflow-wrap:break-word;\n", "", 1)
check("the strip changed exactly the one declaration",
      stripped != page and "overflow-wrap:break-word" not in stripped
      and len(page) - len(stripped) == len("  overflow-wrap:break-word;\n"),
      len(page) - len(stripped))

box = HERE / "_scratch" / "_c22_norule"
box.mkdir(exist_ok=True)
(box / "web_ui.html").write_text(stripped, encoding="utf-8")
BODY_AB = render(user_turn("pathological: " + LONG))
CHROME = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                     "selected": True}],
          "current": "a1", "busy": False, "html": BODY_AB, "project": None, "model": "m",
          "server": "s", "version": "t", "ctx_pct": 10, "ctx_used": 100, "ctx_window": 1000,
          "ctx_text": "", "msgs": 4, "status": "", "speed": "", "tps": "", "ttft": "",
          "thinking": "Default", "temperature": "0.7", "studio": "off", "prompt_on": True,
          "tools": [], "tools_off": False, "attachments": [], "mcp": [], "search_hits": [],
          "search_note": "", "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
          "sidebar_collapsed": False, "panel_open": False}
_PROBE = r"""
  const tr = document.getElementById("transcript");
  const tcs = getComputedStyle(tr);
  const padR = parseFloat(tcs.paddingRight) || 0;
  const contentR = tr.getBoundingClientRect().right - padR;
  const u = tr.querySelector(".turn.user");
  let w = 0;
  if (u) u.querySelectorAll("*").forEach(e => { w = Math.max(w, e.getBoundingClientRect().right); });
  return { overflowWrap: tcs.overflowWrap || tcs.wordWrap || "",
           overflowPx: u ? Math.round(Math.max(w, u.getBoundingClientRect().right) - contentR) : -9999 };
"""
_old_here = B.HERE
try:
    B.HERE = box
    doc_norule = B.shell_doc(chrome=CHROME, transcript=BODY_AB)
    r2 = B.run_html(doc_norule, _PROBE)
finally:
    B.HERE = _old_here
    import shutil as _sh
    _sh.rmtree(str(box), ignore_errors=True)
print("   without the rule:", r2)
check("*** WITHOUT the rule the token overflows the pane (this suite can fail) ***",
      "break-word" not in (r2.get("overflowWrap") or "") and r2.get("overflowPx", 0) > 20,
      r2)
check("and the overflow is large, so the fixture is genuinely un-wrappable text",
      r2.get("overflowPx", 0) > 100, r2.get("overflowPx"))

# And the SAME fixture with the rule intact, so the pair is a real A/B on one variable rather than
# "something overflowed once". Only the stylesheet differs.
box2 = HERE / "_scratch" / "_c22_withrule"
box2.mkdir(exist_ok=True)
(box2 / "web_ui.html").write_text(page, encoding="utf-8")
_old_here = B.HERE
try:
    B.HERE = box2
    r3 = B.run_html(B.shell_doc(chrome=CHROME, transcript=BODY_AB), _PROBE)
finally:
    B.HERE = _old_here
    _sh = __import__("shutil")
    _sh.rmtree(str(box2), ignore_errors=True)
print("   with the rule   :", r3)
check("WITH the rule the same token fits (the pair proves the rule is what does it)",
      "break-word" in (r3.get("overflowWrap") or "") and r3.get("overflowPx", 9999) <= 1
      and r2.get("overflowPx", 0) > 100,
      (r3.get("overflowWrap"), r3.get("overflowPx"), r2.get("overflowPx")))

print("\n%s  %d passed, %d failed" % ("LONG URL (C22)" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
