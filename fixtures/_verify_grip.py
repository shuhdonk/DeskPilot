# -*- coding: utf-8 -*-
r"""Composer grip after the pointer-capture change, plus a regression guard for the harness.

The grip was switched from window-level mouseup to pointer capture for the same reason as the
sash: releasing outside the window never delivered mouseup, leaving body.style.userSelect stuck
at "none" (no text selectable anywhere in the app) and leaking both window listeners.

Proves: the grip still resizes, user-select is restored after release, release WITHOUT an up
leaves nothing stuck (pointercancel path), and - importantly - that synthetic MouseEvent no
longer drives these handlers. A real mouse emits pointerdown then mousedown, so production is
fine; but any test that dispatches MouseEvent('mousedown') now silently does nothing, which is
exactly the vacuous-green shape this project has been bitten by. Asserted here so the old
harness cannot quietly pass while testing nothing.
"""
import io, sys, json, pathlib
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import re

H = open("web_ui.html", encoding="utf-8").read()
body_open = re.search(r"<body[^>]*>", H)
script_at = H.index("<script>")
head_inner = H[H.index("<head>") + len("<head>"):H.index("</head>")]
body_markup = H[body_open.end():script_at]
script_body = H[script_at + len("<script>"):H.index("</script>", script_at)]

CHATS = [{"id": "c%d" % i, "title": "Chat %d" % i, "msgs": 4, "project": ""} for i in range(1, 4)]
STUB = """
window.__calls = [];
(function () {
  const BOOT = {chrome: __C__, css: "", html: "<div></div>", pending_toasts: []};
  window.pywebview = {api: new Proxy({}, {get: (_t, k) => (...a) => {
    window.__calls.push([String(k), a]);
    if (k === 'boot') return Promise.resolve(JSON.parse(JSON.stringify(BOOT)));
    if (k === 'state') return Promise.resolve(JSON.parse(JSON.stringify(BOOT.chrome)));
    return Promise.resolve({});
  }, has: () => true})};
})();
""".replace("__C__", json.dumps({
    "chats": CHATS, "current": "c1", "sidebar": True, "sidebar_width": 300, "tools": [],
    "attachments": [], "search_hits": [], "ui_font_size": 13, "chat_font_size": 13,
    "ctx_used": 10, "ctx_window": 100, "ctx_pct": 10.0, "ctx_source": "t", "temperature": "0.7",
    "thinking": "medium", "studio": "off", "model": "m", "server": "s", "version": "t",
    "title": "t", "project": "", "msgs": 1, "busy": False, "status": "", "send_text": "Send",
    "tools_off": False, "mic_on": False, "tts_on": False, "prompt_on": True, "perm": "ask",
    "mcp": [], "search_q": "", "search_note": "", "speed": "", "ctx_text": "", "id": "c1"}))

DOC = ("<!doctype html><html><head><meta charset='utf-8'><script>" + STUB + "</script>" +
       head_inner + "</head>" + body_open.group(0) + body_markup +
       "<script>" + script_body + "</script></body></html>")
out = pathlib.Path(r"C:\Users\ShuhDonk\Downloads\DeskPilot_Working_Directory"
                   r"\deskpilot_data\playwright_output")
prev = out / "_grip_preview.html"
prev.write_text(DOC, encoding="utf-8")

JS = r"""async (page) => {
  const errs = []; page.on('pageerror', e => errs.push(String(e.message)));
  await page.setViewportSize({width: 1200, height: 820});
  await page.goto(__URL__);
  await page.waitForTimeout(500);

  const h = () => page.evaluate(() => Math.round(document.getElementById('text').getBoundingClientRect().height));
  const sel = () => page.evaluate(() => document.body.style.userSelect || '(empty)');
  const start = await h();
  const grip = await page.evaluate(() => {
    const r = document.getElementById('grip').getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
  });
  if (!grip.x) return JSON.stringify({FATAL: 'no #grip - every probe below would be vacuous'});

  // A. real pointer drag upward (grow). Playwright's mouse emits pointer* events, like a mouse.
  await page.mouse.move(grip.x, grip.y);
  await page.mouse.down();
  for (let i = 1; i <= 6; i++) await page.mouse.move(grip.x, grip.y - 14 * i);
  const mid = await h();
  const selDuring = await sel();
  await page.mouse.up();
  await page.waitForTimeout(150);
  const afterUp = await h();
  const selAfter = await sel();

  // B. drag then release OUTSIDE the viewport: capture must still deliver the up
  await page.mouse.move(grip.x, grip.y);
  await page.mouse.down();
  await page.mouse.move(grip.x, grip.y - 60);
  await page.mouse.move(-40, -40);            // pointer leaves the window before release
  await page.mouse.up();
  await page.waitForTimeout(150);
  const selAfterOutside = await sel();

  // C. pointercancel must clean up too
  const cancelled = await page.evaluate(() => {
    const g = document.getElementById('grip');
    const r = g.getBoundingClientRect();
    const mk = (t) => g.dispatchEvent(new PointerEvent(t, {bubbles: true, clientX: r.x + 3,
        clientY: r.y + 3, button: 0, pointerId: 21, isPrimary: true}));
    mk('pointerdown'); mk('pointermove'); mk('pointercancel');
    return document.body.style.userSelect || '(empty)';
  });

  // D. regression guard: a synthetic MouseEvent('mousedown') must NOT drive these handlers.
  //    Real mice emit pointerdown first, so production is unaffected - but a test that fakes
  //    only MouseEvent would now do nothing, and must not be trusted.
  const legacy = await page.evaluate(() => {
    const before = Math.round(document.getElementById('text').getBoundingClientRect().height);
    const g = document.getElementById('grip'), r = g.getBoundingClientRect();
    const mk = (t, tgt, y) => (tgt || window).dispatchEvent(new MouseEvent(t, {bubbles: true,
        clientX: r.x + 3, clientY: y, button: 0}));
    mk('mousedown', g, r.y + 3);
    for (let i = 1; i <= 5; i++) mk('mousemove', null, r.y + 3 - 20 * i);
    mk('mouseup', null, r.y - 100);
    const after = Math.round(document.getElementById('text').getBoundingClientRect().height);
    return {before, after, moved: after !== before};
  });

  await page.screenshot({path: '_grip_after.png'});
  return JSON.stringify({start, midDragHeight: mid, selDuring, afterUp, selAfter,
    selAfterReleaseOutside: selAfterOutside, selAfterCancel: cancelled,
    legacyMouseEventTest: legacy, grewOnDrag: mid > start,
    restoredOnUp: selAfter === '(empty)', restoredOutside: selAfterOutside === '(empty)',
    restoredOnCancel: cancelled === '(empty)', pageErrors: errs}, null, 1);
}""".replace("__URL__", json.dumps(prev.as_uri()))

p = out / "_grip_shot.js"
p.write_text(JS, encoding="utf-8")
print("wrote", p)
