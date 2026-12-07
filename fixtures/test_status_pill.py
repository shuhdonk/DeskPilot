# -*- coding: utf-8 -*-
r"""v1.2.86: the top-bar activity readout ("\U0001F916 Thinking\u2026 (step 3)") must exist in the web shell.

Owner, 2026-11-12: "the turn counter is gone in the upper right, was a turn counter and would
says like thinking or whatever was happening at the time."

It was never a regression. The Tk build has `status_label` in the top bar (deskpilot.py:11610,
amber COL["warning"], initial text "Ready"), and the web port's `_chrome_state()` has emitted
`"status"` since the beginning - pushed to the page at 20 Hz - but no element ever rendered it.
Every one of the 23 `web_ui.html*` backups has zero status hits, so it was dropped in the
original port rather than removed later. The data was on its way and nowhere to land.

So this suite pins the WHOLE chain, because each half alone would pass without the other:
  backend  _chrome_state() must still emit "status"
  shell    the element must exist, be written by renderChrome, and be amber
  pixels   a long status must not grow the header (`.metrics` is flex-wrap:wrap, so the real
           failure mode is the metrics row wrapping to a second line, not overflowing)
"""
import io
import pathlib
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

fail = []
ok = 0


def check(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail.append(name)
        print("FAIL %s%s" % (name, ("  <- " + str(extra)[:200]) if extra else ""))


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")

print("=== 1. the element exists and renderChrome writes it ===")
check("a #t-status element is in the markup",
      re.search(r'<span id="t-status"[^>]*class="pill"', UI) is not None)
check("it sits in .metrics (the upper-right cluster, not somewhere else)",
      re.search(r'<div class="metrics">\s*<span id="t-status"', UI) is not None,
      "element exists but not as the first metric")
check("renderChrome assigns it from the gated status",
      re.search(r'\$\("t-status"\)\.textContent\s*=\s*stTxt\b', UI) is not None)
check("the gate is busy-only: text while a turn runs, empty at rest (owner 2026-11-13)",
      re.search(r'const stTxt = S\.busy \? \(S\.status \|\| ""\) : "";', UI) is not None)
check("the full text is reachable when truncated (title)",
      re.search(r'\$\("t-status"\)\.title\s*=\s*stTxt', UI) is not None)

print("\n=== 2. it is amber, like COL['warning'] in the Tk build ===")
# --muted was once used undefined here and silently fell back to inherited colour, so the
# token must be proven to exist, not assumed.
check("--warning is a defined token", re.search(r"--warning\s*:\s*#", UI) is not None)
check("#t-status is coloured with it",
      re.search(r"#t-status\{[^}]*color:var\(--warning\)", UI, re.S) is not None)

print("\n=== 3. the backend half still feeds it ===")
WM = (HERE / "web_main.py").read_text(encoding="utf-8", errors="replace")
check("_chrome_state() emits a status key",
      re.search(r'"status"\s*:', WM) is not None,
      "the page would read S.status as undefined forever")
DS = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
check("the app still has _set_status to drive it", "_set_status" in DS)
check("and the Thinking/step wording the owner described is still produced",
      # The real string is f"\U0001F916 Thinking\u2026 (step {step + 1}{_cap})" - note the
      # ELLIPSIS U+2026, not a full stop. An earlier draft of this check searched for
      # "Thinking." and failed on correct code, which is how the wording got pinned exactly.
      re.search(r"Thinking\u2026 \(step ", DS) is not None,
      "status_label exists but nothing sets a thinking message any more")
check("and the at-rest text really is 'Ready'", '"Ready")' in DS)

if not re.search(r"<span id=", UI):
    print("\nSKIP browser half - markup unreadable")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "STATUS PILL OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

import _browser as B

if not B.browser_available():
    print("\nSKIP browser half - no Chromium on this box")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "STATUS PILL OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

STEP = "\U0001f916 Thinking\u2026 (step 3)"   # the app's real wording, copied from deskpilot.py
LONG = ("Tool call: run_shell(command=\"powershell -NoProfile -Command "
        "\u2018Get-Process | Sort-Object CPU -Descending\u2019\", timeout=600)")

print("\n=== 4. browser: it paints the live status ===")
doc = B.shell_doc(chrome={"status": STEP, "busy": True, "model": "test-model",
                          "version": "9.9.9"})
r = B.run_html(doc, """
  const g = id => document.getElementById(id) || {};
  const el = g('t-status');
  const cs = getComputedStyle(el);
  const box = el.getBoundingClientRect();
  return {
    text: el.textContent || '',
    title: el.getAttribute('title') || '',
    color: cs.color,
    display: cs.display,
    w: Math.round(box.width), h: Math.round(box.height),
    headerH: Math.round(document.querySelector('header').getBoundingClientRect().height),
  };
""")
check("the pill shows the status the backend sent", (r.get("text") or "") == STEP, repr(r))
check("it is actually painted (non-zero box, not display:none)",
      (r.get("display") or "none") != "none" and (r.get("w") or 0) > 20, repr(r))
# rgb(210, 153, 34) == #D29922. Asserted as numbers because an undefined var() falls back to
# the inherited colour and still "looks like a pill".
check("computed colour is the amber token, not a silent fallback",
      re.sub(r"\s+", "", r.get("color") or "") == "rgb(210,153,34)", repr(r.get("color")))
check("title carries the same text for the truncated case", (r.get("title") or "") == STEP,
      repr(r.get("title")))

print("\n=== 5. browser: at rest the pill is EMPTY and collapsed (owner 2026-11-13) ===")
# "nothing in it if idle" - and a STALE status must not show either. _set_status keeps the last
# write forever, so the MCP-connect line used to sit in the slot all session and read as a stuck
# 'thinking'.
r2 = B.run_html(B.shell_doc(chrome={"model": "m", "status": "stale idle text"}), """
  const el = document.getElementById('t-status');
  return {text: (el || {}).textContent || '', disp: el ? getComputedStyle(el).display : ''};
""")
check("not busy -> no text, even with a stale status present",
      (r2.get("text") or "") == "", repr(r2))
check("and the empty pill collapses via the file's per-id :empty convention",
      # ⚠ NOT `.pill:empty` - that rule does not exist here. .pill carries padding AND a border,
      # so an emptied pill would paint a stray rounded box in the top bar; the file hides empty
      # readouts per id (line 877), which is why #t-status had to be added to that list.
      re.search(r"#t-status:empty[^{]*\{display:none\}", UI) is not None)
check("and it really is display:none once empty",
      (r2.get("disp") or "x") == "none", repr(r2))

print("\n=== 6. browser: a long status must not grow the header ===")
# .metrics is flex-wrap:wrap. Uncapped, a long status wraps the metrics row to a second line
# and the header gets taller - which shifts the transcript down mid-turn, i.e. the UI jumps
# while the model is working. getBoundingClientRect is the only thing that sees this.
short = B.run_html(B.shell_doc(chrome={"status": STEP, "busy": True, "model": "test-model"}), """
  const h = document.querySelector('header');
  const m = document.querySelector('.metrics');
  return {hh: Math.round(h.getBoundingClientRect().height),
          mh: Math.round(m.getBoundingClientRect().height),
          sw: Math.round(document.getElementById('t-status').getBoundingClientRect().width)};
""")
longr = B.run_html(B.shell_doc(chrome={"status": LONG, "busy": True, "model": "test-model"}), """
  const h = document.querySelector('header');
  const m = document.querySelector('.metrics');
  const el = document.getElementById('t-status');
  const cs = getComputedStyle(el);
  return {hh: Math.round(h.getBoundingClientRect().height),
          mh: Math.round(m.getBoundingClientRect().height),
          sw: Math.round(el.getBoundingClientRect().width),
          scroll: el.scrollWidth,
          ov: cs.overflowX, tt: cs.textOverflow, ws: cs.whiteSpace,
          clipped: el.scrollWidth > Math.ceil(el.getBoundingClientRect().width)};
""")
check("header height is identical for a short and a very long status",
      short.get("hh") == longr.get("hh"), "short=%s long=%s" % (short.get("hh"), longr.get("hh")))
# NOT exact equality on the metrics row: the short status starts with an emoji, and an emoji
# glyph widens the LINE BOX by ~2px, so 22 vs 20 is two one-line rows, not a wrap. The failure
# mode being tested is a SECOND LINE, which would roughly double the height - so assert against
# that, and against the header height too (already checked above, which is the one that matters).
check("the metrics row does not wrap to a second line",
      (longr.get("mh") or 0) < (short.get("mh") or 0) * 1.6,
      "short=%s long=%s" % (short.get("mh"), longr.get("mh")))
check("the long status is truncated rather than wrapped",
      longr.get("ov") == "hidden" and longr.get("tt") == "ellipsis"
      and longr.get("ws") == "nowrap" and longr.get("clipped") is True, repr(longr))
# The cap is doing real work: scrollWidth is the FULL untruncated content width, so the painted
# width must be well under it. (An earlier draft asserted long <= short + 2, which is nonsense -
# of course more text is wider, up to the cap. 209px here IS the 34ch cap: 34 x ~6.1px.)
check("the cap actually clips (painted width << full content width)",
      (longr.get("sw") or 0) < (longr.get("scroll") or 0) * 0.75,
      "painted=%s full=%s" % (longr.get("sw"), longr.get("scroll")))
check("and stays a bounded pill rather than eating the row",
      0 < (longr.get("sw") or 0) <= 260, "width=%s" % longr.get("sw"))

print("\n=== 7. browser: it repaints on a push, and blanks when busy drops ===")
r3 = B.run_html(B.shell_doc(chrome={"busy": True, "status": "Ready"}), """
  window.dpUpdate({type: 'chrome', chrome: {busy: true, status: '\\u23f9 Stopping.', model: 'm',
                                            version: '9.9.9'}});
  const mid = (document.getElementById('t-status') || {}).textContent || '';
  window.dpUpdate({type: 'chrome', chrome: {busy: false, status: '\\u23f9 Stopping.', model: 'm',
                                            version: '9.9.9'}});
  return {mid: mid, after: (document.getElementById('t-status') || {}).textContent || ''};
""")
check("a chrome push while busy repaints the pill",
      (r3.get("mid") or "") == "\u23f9 Stopping.", repr(r3))
check("and the SAME status blanks out once busy is false",
      (r3.get("after") or "") == "", repr(r3))

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "STATUS PILL OK", ok, len(fail)))
for n in fail:
    print("  - %s" % n)
sys.exit(1 if fail else 0)
