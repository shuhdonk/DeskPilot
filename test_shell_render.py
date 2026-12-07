# -*- coding: utf-8 -*-
r"""Browser-driven proof of the shell's interactive surface.

This file is what Batch 0 was for. The checks below previously lived in `_verify_sash.py`,
`_verify_grip.py` and `_verify_composer.py` — three of the 15 visual proofs that **nothing ever
ran**. They only fired when a human remembered to, which is how the 2026-11-09 sidebar bug stayed
green all evening: the gate ran 8 suites and zero proofs.

Everything here runs headless through `_browser.py` (the Chromium already on disk), so it executes
on every gate pass at ~0.4 s per page.

⚠ Every section starts with a VACUITY GUARD that returns FATAL if the element it is about to probe
is missing. Two harnesses passed while testing nothing this week — one closed with `destroy()`,
one dispatched `MouseEvent` at pointer-capture handlers that ignore it. A check that cannot fail is
worse than no check.
"""
import io
import json
import sys
import pathlib

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _browser as B

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


if not B.browser_available():
    print("SKIP  no ms-playwright chromium on disk - install the Playwright MCP browser")
    sys.exit(0)

# ── 1. the shell boots and paints real chrome ───────────────────────────────────────────────
print("=== shell boots ===")
doc = B.shell_doc(chrome={"tools": [{"name": n, "label": n, "state": s, "tip": ""}
                                    for n, s in (("grep", "always"), ("bash", "ask"),
                                                 ("write", "off"))]})
try:
    r = B.run_html(doc, """
      const out = {};
      out.hasSash = !!document.getElementById('sash');
      out.hasGrip = !!document.getElementById('grip');
      out.hasText = !!document.getElementById('text');
      out.chips = document.querySelectorAll('.tb-chip').length;
      out.chatRows = document.querySelectorAll('.chatrow').length;
      out.sideW = Math.round(document.querySelector('.sidebar').getBoundingClientRect().width);
      out.title = (document.getElementById('t-model') || {}).textContent || '';
      out.calls = (window.__calls || []).map(c => c[0]);
      return out;
    """)
except Exception as e:
    print("FATAL browser run failed: %s" % str(e)[:400])
    sys.exit(2)

check("page had no JS errors", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:300])
check("sash exists (every drag check below depends on it)", r.get("hasSash") is True)
check("grip exists", r.get("hasGrip") is True)
check("composer textarea exists", r.get("hasText") is True)
check("boot() was called through the bridge", "boot" in (r.get("calls") or []),
      str(r.get("calls"))[:200])
check("tool chips rendered from Python state", r.get("chips") == 3, "chips=%r" % r.get("chips"))
check("chat list rendered", r.get("chatRows") == 2, "rows=%r" % r.get("chatRows"))
check("sidebar applied the persisted width (300, not the 246 fallback)",
      r.get("sideW") == 300, "sideW=%r" % r.get("sideW"))
check("top bar shows the model", "test-model" in (r.get("title") or ""), repr(r.get("title")))

# ── 2. the sash: drag, release, survive a chrome push ───────────────────────────────────────
print("\n=== sidebar sash (the 2026-11-09 bug) ===")
r2 = B.run_html(B.shell_doc(), """
  const out = {};
  const sash = document.getElementById('sash');
  const side = document.querySelector('.sidebar');
  if (!sash || !side) return {FATAL: 'no #sash/.sidebar - the checks below would be vacuous'};
  const W = () => Math.round(side.getBoundingClientRect().width);
  const r = sash.getBoundingClientRect();
  const cx = r.x + r.width / 2, cy = r.y + 120;
  const mk = (t, x) => sash.dispatchEvent(new PointerEvent(t, {bubbles: true, clientX: x,
      clientY: cy, button: 0, pointerId: 3, isPrimary: true}));
  out.before = W();
  out.captureAsked = typeof sash.setPointerCapture === 'function';
  mk('pointerdown', cx);
  for (let i = 1; i <= 6; i++) mk('pointermove', cx - 40 * i);
  out.midDrag = W();
  mk('pointerup', cx - 240);
  out.afterRelease = W();
  out.saved = (window.__calls || []).filter(c => c[0] === 'set_sidebar_width').map(c => c[1]);
  // A chrome push must not undo the drag: renderChrome re-applies the persisted width, and while
  // sideDragging stayed true it suppressed that - which is what made the bug invisible.
  S.sidebar_width = out.afterRelease;
  renderChrome();
  out.afterChromePush = W();
  // Releasing outside the window must still clean up (pointer capture is what guarantees it).
  mk('pointerdown', cx);
  mk('pointermove', cx - 80);
  return out;
""")
check("no JS errors during drag", not r2.get("__dpErrors"), str(r2.get("__dpErrors"))[:200])
check("sash uses pointer capture", r2.get("captureAsked") is True)
check("drag changed the width", r2.get("midDrag") and r2["midDrag"] != r2.get("before"),
      "%s -> %s" % (r2.get("before"), r2.get("midDrag")))
check("width held after release", r2.get("afterRelease") == r2.get("midDrag"),
      "%s vs %s" % (r2.get("afterRelease"), r2.get("midDrag")))
check("the drag was persisted through the bridge", len(r2.get("saved") or []) >= 1,
      str(r2.get("saved"))[:120])
check("a chrome push did not clobber the dragged width",
      r2.get("afterChromePush") == r2.get("afterRelease"),
      "%s vs %s" % (r2.get("afterChromePush"), r2.get("afterRelease")))

# ── 3. the composer grip: cap, floor, cleanup ───────────────────────────────────────────────
print("\n=== composer grip ===")
r3 = B.run_html(B.shell_doc(), """
  const out = {};
  const g = document.getElementById('grip'), ta = document.getElementById('text');
  if (!g || !ta) return {FATAL: 'no #grip/#text - vacuous'};
  const H = () => Math.round(ta.getBoundingClientRect().height);
  const r = g.getBoundingClientRect();
  const mk = (t, y) => g.dispatchEvent(new PointerEvent(t, {bubbles: true, clientX: r.x + 3,
      clientY: y, button: 0, pointerId: 9, isPrimary: true}));
  out.start = H();
  out.capBefore = getComputedStyle(ta).maxHeight;
  mk('pointerdown', r.y + 3);
  for (let i = 1; i <= 10; i++) mk('pointermove', r.y + 3 - 22 * i);   // ask for ~220px more
  out.midDrag = H();
  mk('pointerup', r.y + 3 - 220);
  out.afterDrag = H();
  out.selAfterUp = document.body.style.userSelect || '(empty)';
  out.saved = (window.__calls || []).filter(c => c[0] === 'set_composer_height').map(c => c[1]);
  // Typing must not collapse a dragged box (autosize used to rewrite the height on every key).
  ta.value = 'x';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  out.afterTyping = H();
  // A synthetic MouseEvent must NOT drive these handlers - otherwise a MouseEvent harness would
  // pass while testing nothing.
  const before = H();
  const mmk = (t, tgt, y) => (tgt || window).dispatchEvent(new MouseEvent(t, {bubbles: true,
      clientX: r.x + 3, clientY: y, button: 0}));
  mmk('mousedown', g, r.y + 3);
  for (let i = 1; i <= 5; i++) mmk('mousemove', null, r.y + 3 - 20 * i);
  mmk('mouseup', null, r.y - 100);
  out.legacyMoved = H() !== before;
  return out;
""")
check("no JS errors in the grip path", not r3.get("__dpErrors"), str(r3.get("__dpErrors"))[:200])
check("drag grew the box past the old 220px CSS cap", (r3.get("afterDrag") or 0) > 220,
      "afterDrag=%r capBefore=%r" % (r3.get("afterDrag"), r3.get("capBefore")))
check("typing did NOT collapse the dragged height",
      (r3.get("afterTyping") or 0) >= (r3.get("afterDrag") or 0) - 2,
      "%s -> %s" % (r3.get("afterDrag"), r3.get("afterTyping")))
check("user-select restored after release", r3.get("selAfterUp") == "(empty)",
      repr(r3.get("selAfterUp")))
check("the height was persisted", len(r3.get("saved") or []) >= 1, str(r3.get("saved"))[:120])
check("legacy MouseEvent does NOT drive these handlers (harness guard)",
      r3.get("legacyMoved") is False, "it moved, so a MouseEvent harness would be vacuous")

# ── 4. a stored composer height is applied on boot ──────────────────────────────────────────
print("\n=== stored composer height applied at boot ===")
r4 = B.run_html(B.shell_doc(chrome={"composer_height": 300}), """
  const ta = document.getElementById('text');
  if (!ta) return {FATAL: 'no #text'};
  return {h: Math.round(ta.getBoundingClientRect().height),
          cap: getComputedStyle(ta).maxHeight,
          varCap: getComputedStyle(document.documentElement).getPropertyValue('--text-max').trim()};
""")
check("boot applied the stored 300px height", r4.get("h") == 300, "h=%r" % r4.get("h"))
check("the CSS cap was raised to meet it (not left at 220)", r4.get("cap") == "300px",
      "cap=%r varCap=%r" % (r4.get("cap"), r4.get("varCap")))

# ── 5. the one-line box: the owner's "a lot of empty space above and below" ────────────
print("\n=== composer vertical air ===")
r5 = B.run_html(B.shell_doc(chrome={"chat_font_size": 16, "composer_height": 0}), """
  const ta = document.getElementById('text');
  ta.value = 'jkldfqsdfqdfq';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  const cs = getComputedStyle(ta);
  const probe = document.createElement('span');
  /* font-size/family only, line-height:1 - the `font` shorthand carries line-height and would
     measure the LINE box, reporting half-leading as 0. */
  probe.style.cssText = 'position:absolute;visibility:hidden;line-height:1;display:inline-block;' +
                        'font-size:' + cs.fontSize + ';font-family:' + cs.fontFamily;
  probe.textContent = 'H'; document.body.appendChild(probe);
  const glyph = probe.getBoundingClientRect().height; probe.remove();
  const half = (parseFloat(cs.lineHeight) - glyph) / 2;
  return {
    cfs: cs.fontSize, lh: parseFloat(cs.lineHeight), glyph: Math.round(glyph * 10) / 10,
    minH: parseFloat(cs.minHeight), h: Math.round(ta.getBoundingClientRect().height),
    padTop: parseFloat(cs.paddingTop), padBottom: parseFloat(cs.paddingBottom),
    above: Math.round((half + parseFloat(cs.paddingTop)) * 10) / 10,
    below: Math.round((half + parseFloat(cs.paddingBottom)) * 10) / 10,
    card: Math.round(document.querySelector('.composer').getBoundingClientRect().height),
  };
""")
check("no JS errors in the composer path", not r5.get("__dpErrors"), str(r5.get("__dpErrors"))[:200])
# The old shape at cfs 16: line-height 1.5 -> 4px half-leading each side, plus 6/4 padding = 10px
# above the glyph and 8 below, inside a 34px box. Those numbers are what the owner saw.
check("the floor is one line box plus this element's own padding, not more",
      r5.get("minH") == 25, "minH=%r (cfs 16 -> 16*1.25 + 5)" % r5.get("minH"))
check("a single typed line renders at the floor, not taller", r5.get("h") == 25,
      "h=%r" % r5.get("h"))
check("space above the typed line is <= 6px (was 10)", (r5.get("above") or 99) <= 6, r5)
check("space below the line inside the box is <= 5px (was 8)", (r5.get("below") or 99) <= 5, r5)
check("the whole composer card is under 100px at cfs 16 (was 117)",
      (r5.get("card") or 999) < 100, "card=%r" % r5.get("card"))
check("the glyph is still legibly sized (we shrank air, not text)",
      r5.get("cfs") == "16px" and r5.get("glyph") == 16, r5)

# A pin at or below the floor expresses no preference and must NOT freeze the box. Measured on the
# owner's profile: stored 34px was exactly the OLD floor at cfs 16, so it silently pinned the box and
# every later CSS change was invisible.
print("\n=== a stale pin must not freeze the box ===")
r6 = B.run_html(B.shell_doc(chrome={"chat_font_size": 16, "composer_height": 25}), """
  const ta = document.getElementById('text');
  ta.value = 'one line';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  const one = Math.round(ta.getBoundingClientRect().height);
  ta.value = 'line one\\nline two\\nline three';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  return {one: one, three: Math.round(ta.getBoundingClientRect().height)};
""")
check("a pin equal to the floor still autosizes to three lines",
      (r6.get("three") or 0) > (r6.get("one") or 0), r6)
r7 = B.run_html(B.shell_doc(chrome={"chat_font_size": 16, "composer_height": 300}), """
  const ta = document.getElementById('text');
  ta.value = 'short';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  return {h: Math.round(ta.getBoundingClientRect().height)};
""")
check("a REAL drag height is still honoured (the fix does not eat preferences)",
      r7.get("h") == 300, "h=%r" % r7.get("h"))

# THE OWNER'S LITERAL CASE: stored 34 at chat_font_size 16. 34 is ABOVE the new 25px floor, so the
# first fix (ignore pins <= floor) did nothing for it - it was the OLD floor (16*1.5+10), written by
# a stray click on the handle. This is the check that would have been missing had I stopped at the
# general rule.
print("\n=== the owner's stored 34px at cfs 16 is a legacy floor, not a preference ===")
r9 = B.run_html(B.shell_doc(chrome={"chat_font_size": 16, "composer_height": 34}), """
  const ta = document.getElementById('text');
  ta.value = 'one line';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  return {h: Math.round(ta.getBoundingClientRect().height),
          minH: parseFloat(getComputedStyle(ta).minHeight)};
""")
check("a stored 34 at cfs 16 no longer freezes the box at 34", r9.get("h") != 34, r9)
check("it renders at the new floor instead", r9.get("h") == r9.get("minH"), r9)
# And a deliberate drag that happens to land on a legacy-floor value at a DIFFERENT font size must
# still be honoured - the rule keys off cfs, so 34 at cfs 12 (old floor 28) is a real preference.
r10 = B.run_html(B.shell_doc(chrome={"chat_font_size": 12, "composer_height": 34}), """
  const ta = document.getElementById('text');
  ta.value = 'short';
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  return {h: Math.round(ta.getBoundingClientRect().height),
          legacy: Math.round(12 * 1.5 + 10)};
""")
check("34 at cfs 12 is a real drag (old floor there is 28) and is kept",
      r10.get("h") == 34, "h=%r legacy=%r" % (r10.get("h"), r10.get("legacy")))

# A click on the grip with no movement used to persist the current height as a permanent pin.
print("\n=== a click on the grip is not a drag ===")
r8 = B.run_html(B.shell_doc(chrome={"chat_font_size": 16, "composer_height": 0}), """
  const g = document.getElementById('grip'), ta = document.getElementById('text');
  if (!g || !ta) return {FATAL: 'no #grip/#text - vacuous'};
  const r = g.getBoundingClientRect();
  const mk = (t, y) => g.dispatchEvent(new PointerEvent(t, {bubbles: true, clientX: r.x + 3,
      clientY: y, button: 0, pointerId: 11, isPrimary: true}));
  const before = Math.round(ta.getBoundingClientRect().height);
  mk('pointerdown', r.y + 3);
  mk('pointerup', r.y + 3);                       // no movement at all
  return {before: before, after: Math.round(ta.getBoundingClientRect().height),
          saved: (window.__calls || []).filter(c => c[0] === 'set_composer_height').map(c => c[1]),
          sel: document.body.style.userSelect || '(empty)'};
""")
check("a no-movement grip click persists NOTHING",
      not (r8.get("saved") or []), "saved=%s - a stray click would freeze the box" % r8.get("saved"))
check("and leaves the height unchanged", r8.get("before") == r8.get("after"), r8)
check("user-select is still restored on that path", r8.get("sel") == "(empty)", r8)

print("\n%s  %d passed, %d failed" % ("SHELL RENDER OK" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
