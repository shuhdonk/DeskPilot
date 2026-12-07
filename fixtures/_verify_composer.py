# -*- coding: utf-8 -*-
r"""Composer height: the cap fix, the autosize floor, and persistence.

Three defects were measured before patching (via _measure_cap.py):
  * CSS max-height:220px silently defeated the grip - a drag to 420 set the inline style to
    420px and the box RENDERED 220px, so the top half of the drag range did nothing.
  * autosize() rewrote ta.style.height on every keystroke, collapsing a dragged box (300px ->
    30px on the first input).
  * nothing persisted the height at all: no settings key, no save call, no apply path.

Proves each fix, and that a stored height is applied on boot. Uses PointerEvent (a synthetic
MouseEvent starts nothing on these capture-based handlers - asserted in the legacy control).
Vacuity-guarded: bails out if #grip or #text is missing, so it cannot pass while testing nothing.
"""
import io, sys, json, pathlib, re, subprocess
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

H = open("web_ui.html", encoding="utf-8").read()
body_open = re.search(r"<body[^>]*>", H)
script_at = H.index("<script>")
head_inner = H[H.index("<head>") + len("<head>"):H.index("</head>")]
body_markup = H[body_open.end():script_at]
script_body = H[script_at + len("<script>"):H.index("</script>", script_at)]

CHATS = [{"id": "c%d" % i, "title": "Chat %d" % i, "msgs": 4, "project": ""} for i in range(1, 4)]


def doc(composer_height):
    chrome = {
        "chats": CHATS, "current": "c1", "sidebar": True, "sidebar_width": 300, "tools": [],
        "attachments": [], "search_hits": [], "ui_font_size": 13, "chat_font_size": 13,
        "composer_height": composer_height,
        "ctx_used": 10, "ctx_window": 100, "ctx_pct": 10.0, "ctx_source": "t",
        "temperature": "0.7", "thinking": "medium", "studio": "off", "model": "m",
        "server": "s", "version": "t", "title": "t", "project": "", "msgs": 1, "busy": False,
        "status": "", "send_text": "Send", "tools_off": False, "mic_on": False,
        "tts_on": False, "prompt_on": True, "perm": "ask", "mcp": [], "search_q": "",
        "search_note": "", "speed": "", "ctx_text": "", "id": "c1"}
    stub = """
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
""".replace("__C__", json.dumps(chrome))
    return ("<!doctype html><html><head><meta charset='utf-8'><script>" + stub + "</script>" +
            head_inner + "</head>" + body_open.group(0) + body_markup +
            "<script>" + script_body + "</script></body></html>")


out = pathlib.Path(r"C:\Users\ShuhDonk\Downloads\DeskPilot_Working_Directory"
                   r"\deskpilot_data\playwright_output")
p0 = out / "_ch_zero.html"; p0.write_text(doc(0), encoding="utf-8")
p3 = out / "_ch_stored.html"; p3.write_text(doc(300), encoding="utf-8")

JS = r"""async (page) => {
  const errs = []; page.on('pageerror', e => errs.push(String(e.message)));
  await page.setViewportSize({width: 1200, height: 900});
  const R = {};
  const h = () => page.evaluate(() => Math.round(document.getElementById('text').getBoundingClientRect().height));
  const calls = () => page.evaluate(() => window.__calls.filter(c => c[0] === 'set_composer_height'));

  // ── A. stored height applied on boot ───────────────────────────────────────
  await page.goto(__STORED__);
  await page.waitForTimeout(600);
  R.bootAtStoredHeight = await h();
  R.bootVarTextMax = await page.evaluate(() =>
    getComputedStyle(document.documentElement).getPropertyValue('--text-max').trim());

  // ── B. drag past the old 220 cap now actually renders ─────────────────────
  const grip = await page.evaluate(() => {
    const r = document.getElementById('grip').getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
  });
  if (!grip.x) return JSON.stringify({FATAL: 'no #grip - every probe below would be vacuous'});
  await page.mouse.move(grip.x, grip.y);
  await page.mouse.down();
  for (let i = 1; i <= 8; i++) await page.mouse.move(grip.x, grip.y - 22 * i);   // ask ~176 more
  const midDrag = await h();
  await page.mouse.up();
  await page.waitForTimeout(250);
  R.afterDragRendered = await h();
  R.capDefeated = R.afterDragRendered <= 221;
  R.persistCalls = await calls();
  R.Scomposer = await page.evaluate(() => S.composer_height);

  // ── C. typing must NOT collapse the pinned box ────────────────────────────
  await page.evaluate(() => {
    const ta = document.getElementById('text');
    ta.value = 'x';
    ta.dispatchEvent(new Event('input', {bubbles: true}));
  });
  await page.waitForTimeout(120);
  R.afterTypingOneChar = await h();

  // ── D. typing MORE may still grow past the floor (it is a floor, not a cap) ─
  await page.evaluate(() => {
    const ta = document.getElementById('text');
    ta.value = Array.from({length: 60}, (_, i) => 'line ' + i).join('\n');
    ta.dispatchEvent(new Event('input', {bubbles: true}));
  });
  await page.waitForTimeout(150);
  R.afterTyping60Lines = await h();

  // ── E. double-click resets to autosize ────────────────────────────────────
  await page.evaluate(() => document.getElementById('grip')
    .dispatchEvent(new MouseEvent('dblclick', {bubbles: true, cancelable: true})));
  await page.waitForTimeout(200);
  R.afterDblClick = await h();
  R.SafterDblClick = await page.evaluate(() => S.composer_height);
  R.persistCallsAfterDbl = await calls();

  // ── F. user-select restored, and the legacy MouseEvent control ────────────
  R.userSelect = await page.evaluate(() => document.body.style.userSelect || '(empty)');
  R.legacy = await page.evaluate(() => {
    const ta = document.getElementById('text');
    const before = Math.round(ta.getBoundingClientRect().height);
    const g = document.getElementById('grip'), r = g.getBoundingClientRect();
    const mk = (t, tgt, y) => (tgt || window).dispatchEvent(new MouseEvent(t, {bubbles: true,
        clientX: r.x + 3, clientY: y, button: 0}));
    mk('mousedown', g, r.y + 3);
    for (let i = 1; i <= 5; i++) mk('mousemove', null, r.y + 3 - 20 * i);
    mk('mouseup', null, r.y - 100);
    return {before, after: Math.round(ta.getBoundingClientRect().height)};
  });

  // ── G. with no stored height, the box stays one line and autosizes ────────
  await page.goto(__ZERO__);
  await page.waitForTimeout(600);
  R.zeroBootHeight = await h();
  R.zeroVarTextMax = await page.evaluate(() =>
    getComputedStyle(document.documentElement).getPropertyValue('--text-max').trim());
  R.pageErrors = errs;
  return JSON.stringify(R, null, 1);
}""".replace("__STORED__", json.dumps(p3.as_uri())).replace("__ZERO__", json.dumps(p0.as_uri()))

p = out / "_composer_shot.js"
p.write_text(JS, encoding="utf-8")
print("wrote", p)
