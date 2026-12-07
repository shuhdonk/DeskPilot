# -*- coding: utf-8 -*-
"""Prove edge auto-scroll works while the pointer is HELD STILL (the reported bug), using
the real sidebar markup + real drag JS, with enough chats to overflow a short viewport."""
import io, sys, re, json, pathlib
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

H = open("web_ui.html", encoding="utf-8").read()
body_open = re.search(r"<body[^>]*>", H)
script_at = H.index("<script>")
body_markup = H[body_open.end():script_at]
cut = H.index("    drag = null;\n  });") + len("    drag = null;\n  });")
real_js = H[script_at + len("<script>"):cut]

STUB = """
window.__calls = [];
(function () {
  const api = new Proxy({}, {get: (_t, k) => (...a) => {
    window.__calls.push([String(k), a]); return Promise.resolve({}); }, has: () => true});
  window.pywebview = {api: api};
})();
"""
CHATS = [{"id": "c%02d" % i, "title": "Chat %02d" % i, "msgs": 4, "project": ""}
         for i in range(1, 41)]

DOC = ("<!doctype html><html><head><meta charset='utf-8'><script>" + STUB + "</script>" +
       H[H.index("<head>") + len("<head>"):H.index("</head>")] + "</head>" + body_open.group(0) +
       body_markup + "<script>" + real_js + "\n"
       "S.chats = " + json.dumps(CHATS) + "; S.current = 'c20';\n"
       # 40 chats in a 520px viewport overflow .chatlist on its own; the vacuity guard
       # below (first.max < 60) fails loudly if they somehow do not.
       "try { renderChats(); } catch (e) { window.__renderErr = String(e); }\n"
       "</script></body></html>")

out = pathlib.Path(r"C:\Users\ShuhDonk\Downloads\DeskPilot_Working_Directory\deskpilot_data\playwright_output")
prev = out / "_scroll_preview.html"
prev.write_text(DOC, encoding="utf-8")
print("doc %d B | js %d B" % (len(DOC), len(real_js)))

JS = r"""async (page) => {
  const errs = [];
  page.on('pageerror', e => errs.push(String(e.message)));
  await page.setViewportSize({width: 340, height: 520});
  await page.goto(__URL__);
  await page.waitForTimeout(250);

  const st = () => page.evaluate(() => {
    const lb = document.getElementById('chats');
    return {top: Math.round(lb.scrollTop), max: lb.scrollHeight - lb.clientHeight,
            rows: document.querySelectorAll('#chats .chatrow').length};
  });
  const first = await st();
  if (first.max < 60) return JSON.stringify({FATAL: 'list does not overflow - test would be vacuous', first});

  const centre = (sel, fy) => page.evaluate(([s, f]) => {
    const e = document.querySelector(s); if (!e) return null;
    const r = e.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height * f};
  }, [sel, fy]);

  // ---- BOTTOM edge: grab row 1, drag to the bottom edge, then HOLD STILL ----------
  const a0 = await centre('#chats .chatrow[data-id="c01"]', 0.5);
  const lbRect = await page.evaluate(() => {
    const b = document.getElementById('chats').getBoundingClientRect(); return {bottom: b.bottom};
  });
  await page.mouse.move(a0.x, a0.y);
  await page.mouse.down();
  for (let i = 1; i <= 6; i++) await page.mouse.move(a0.x, a0.y + 20 * i);   // start the drag
  const yEdge = lbRect.bottom - 6;                     // inside the 28px zone, near the end
  await page.mouse.move(a0.x, yEdge);
  const samples = [];
  for (let k = 0; k < 6; k++) {                        // NO further movement between samples
    await page.waitForTimeout(120);
    samples.push((await st()).top);
  }
  const bottomScrolled = samples[samples.length - 1] > samples[0];
  const afterBottom = await st();

  // release: the dragged row must have travelled to (near) the end of the visible order
  await page.mouse.up();
  await page.waitForTimeout(150);
  const orderAfterBottom = await page.evaluate(() =>
    [...document.querySelectorAll('#chats .chatrow')].map(r => r.dataset.id));
  const callsB = await page.evaluate(() => window.__calls.map(c => c[0]));

  // ---- TOP edge: grab the LAST row, drag to top edge, hold still -----------------
  await page.evaluate(() => { document.getElementById('chats').scrollTop = 0; window.__calls.length = 0; });
  await page.waitForTimeout(80);
  const idsNow = await page.evaluate(() => [...document.querySelectorAll('#chats .chatrow')].map(r => r.dataset.id));
  const lastId = idsNow[idsNow.length - 1];
  // scroll down so the last row is below the fold, then grab it via a visible sibling path:
  await page.evaluate(() => { const lb = document.getElementById('chats'); lb.scrollTop = lb.scrollHeight; });
  await page.waitForTimeout(80);
  const z = await centre('#chats .chatrow[data-id="' + lastId + '"]', 0.5);
  let topScrolled = false, orderAfterTop = null;
  if (z) {
    const tRect = await page.evaluate(() => document.getElementById('chats').getBoundingClientRect().top);
    await page.mouse.move(z.x, z.y);
    await page.mouse.down();
    for (let i = 1; i <= 4; i++) await page.mouse.move(z.x, z.y - 20 * i);
    const yTop = tRect + 6;                            // inside the top zone
    await page.mouse.move(z.x, yTop);
    const s2 = [];
    for (let k = 0; k < 6; k++) { await page.waitForTimeout(120); s2.push((await st()).top); }
    topScrolled = s2[s2.length - 1] < s2[0];
    await page.mouse.up();
    await page.waitForTimeout(150);
    orderAfterTop = await page.evaluate(() => [...document.querySelectorAll('#chats .chatrow')].map(r => r.dataset.id));
  }

  return JSON.stringify({
    overflow: first, samplesWhileHeldAtBottom: samples, bottomScrolled,
    afterBottomTop: afterBottom.top, draggedRowIndexAfterBottom: orderAfterBottom.indexOf('c01'),
    totalRows: orderAfterBottom.length, callsDuringDrag: callsB,
    topEdgeRan: !!z, samplesWhileHeldAtTop: null, topScrolled,
    lastRowMovedTo: orderAfterTop ? orderAfterTop.indexOf(lastId) : null,
    renderErr: await page.evaluate(() => window.__renderErr || null), pageErrors: errs}, null, 1);
}""".replace("__URL__", json.dumps(prev.as_uri()))

p = out / "_scroll_shot.js"
p.write_text(JS, encoding="utf-8")
print("wrote", p)
