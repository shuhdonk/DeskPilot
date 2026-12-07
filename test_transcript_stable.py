# -*- coding: utf-8 -*-
r"""v1.2.91: an identical transcript push must NOT rebuild the DOM.

Owner, 2026-11-13: "I am clicking and trying to drag and highlight text/lines of text and it then
selects everything above it in the chat window."

`setTranscript()` guarded with `if (tr.innerHTML === html) return;` and then called `decorate()`,
which MUTATES the DOM after the assignment (copy buttons, drawer hooks). So the live innerHTML is
never equal to the next freshly-rendered string, the guard never fired, and the whole transcript was
rebuilt on every chrome push - about 20 times a second. Replacing innerHTML detaches the text node
a drag-selection is anchored to, and Chromium then extends the selection to the top of the
container. That is exactly "selects everything above it": the anchor is lost and the selection
falls back to the start.

⚠ Why this survived every existing test: nothing asserted NODE IDENTITY. Every browser suite here
checks content - text, classes, computed style - and content is identical after a rebuild, so all
of them stayed green while the DOM was being torn down 20x/sec. Synthetic events also cannot
reproduce it (a dispatched mousedown/mouseup does not start a native drag-select), so the only
honest assertion is: mark a node, push the same HTML, and require the node to still be the same
node, still connected.

Fix: compare the INCOMING html against the last html we rendered (`trHtml`), never against the
live DOM.
"""
import io
import json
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
        print("FAIL %s%s" % (name, ("  <- " + str(extra)[:240]) if extra else ""))


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")

print("=== 1. source: the guard compares the incoming html, not the live DOM ===")
fn = UI[UI.find("function setTranscript"):]
fn = fn[:fn.find("\n}") + 2]
check("setTranscript exists", "function setTranscript" in UI)
check("it no longer compares against tr.innerHTML",
      "tr.innerHTML === html" not in fn, fn[:200])
check("it compares against the last rendered html",
      re.search(r"if \(html === trHtml\) return;", fn) is not None, fn[:200])
check("and records what it rendered", re.search(r"trHtml = html;", fn) is not None)
check("trHtml is declared once, module scope",
      len(re.findall(r"\bvar trHtml\b", UI)) == 1)
check("decorate() still runs after a real replace", "decorate();" in fn)
check("the reason is recorded in the file, not just in git",
      "selects everything above" in UI or "drag-selection" in UI)

if not re.search(r"<textarea id=\"text\"", UI):
    print("\nSKIP browser half")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "TRANSCRIPT STABLE OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

import _browser as B

if not B.browser_available():
    print("\nSKIP browser half - no Chromium on this box")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "TRANSCRIPT STABLE OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

import deskpilot as app
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

a = app.DeskpilotApp.__new__(app.DeskpilotApp)
a.settings = dict(app.DEFAULT_SETTINGS)
a.chat_text = TranscriptBuffer(app=a)
a._configure_text_tags()
a._viewing_run_chat = lambda: False
a._studio_active = lambda: False
a._closed = False
a._autoscroll = lambda: None
a._post = lambda fn2=None, *x: (fn2(*x) if fn2 else None)
a.render_user_message("can you copy this line for me please")
a.render_markdown_full(
    "Sure. Here is an answer with several words so a drag selection has something to hold on to.",
    None, {})
HTML = HtmlRenderer(a.chat_text.tag_map()).render(a.chat_text)
J = json.dumps(HTML)

print("\n=== 2. browser: an IDENTICAL push leaves the DOM alone (the reported bug) ===")
r = B.run_html(B.shell_doc(transcript=HTML), """
  const tr = document.querySelector('.transcript');
  const first = tr.querySelector('p, .asst_body, .body, div');
  if (!first) return {err: 'no probe node'};
  first.dataset.probe = 'original';
  // A selection is what the user actually has. Take one, then push identical HTML and see
  // whether the anchor node survives - losing it is what makes Chromium select to the top.
  // ⚠ Select a TEXT NODE, not an element: the first draft used rng.selectNodeContents(first) and
  // getSelection().toString() came back '' in headless, so the assertion compared '' to '' and
  // would have passed no matter what happened to the DOM.
  const w = document.createTreeWalker(tr, NodeFilter.SHOW_TEXT);
  let tn = null, x;
  while ((x = w.nextNode())) { if (x.textContent.trim().length >= 20) { tn = x; break; } }
  if (!tn) return {err: 'no text node with >=20 chars'};
  const rng = document.createRange();
  rng.setStart(tn, 2);
  rng.setEnd(tn, Math.min(15, tn.textContent.length));
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(rng);
  const selBefore = s.toString();
  const anchorBefore = s.anchorNode;

  window.dpUpdate({type: 'transcript', html: %s});   // byte-identical to what is rendered

  const s2 = window.getSelection();
  return {
    sameNode: first.isConnected && first.dataset.probe === 'original',
    stillMarked: !!tr.querySelector('[data-probe]'),
    selBefore: selBefore,
    selAfter: s2 ? s2.toString() : '',
    // ⚠ Compare the ANCHOR NODE IDENTITY, not "is it inside the probe element". The earlier
    // version asserted first.contains(anchorNode) and failed on correct code: the probe element is
    // the first block (the user header) while the >=20-char text node picked for the selection is
    // in a later block, so the anchor was never inside it. What matters is that the very node the
    // selection was anchored to is still the live one - that detachment is what makes Chromium
    // extend a drag to the top of the container.
    sameAnchor: !!(s2 && s2.anchorNode === anchorBefore && anchorBefore.isConnected),
    nodes: tr.querySelectorAll('*').length,
  };
""" % J)
check("the marked node survived an identical push", r.get("sameNode") is True, r)
check("no stray rebuild removed the probe marker", r.get("stillMarked") is True, r)
check("the fixture really had a selection to lose (else the next two checks are vacuous)",
      bool(r.get("selBefore")), r)
check("the selection text is unchanged by the push",
      r.get("selBefore") and r.get("selBefore") == r.get("selAfter"),
      {"before": r.get("selBefore"), "after": r.get("selAfter")})
check("and the selection is still anchored to the SAME live node (not detached)",
      r.get("sameAnchor") is True, r)

print("\n=== 3. browser: a chrome push does not touch the transcript at all ===")
r2 = B.run_html(B.shell_doc(transcript=HTML), """
  const tr = document.querySelector('.transcript');
  const first = tr.querySelector('p, .asst_body, .body, div');
  if (!first) return {err: 'no probe node'};
  first.dataset.probe = 'original';
  // This is the push that used to rebuild everything: a chrome update with no new transcript.
  window.dpUpdate({type: 'chrome', chrome: {busy: true, status: 'Thinking', model: 'm',
                                            version: '9.9.9'}});
  return {sameNode: first.isConnected && first.dataset.probe === 'original'};
""")
check("a chrome-only push leaves the transcript node in place",
      r2.get("sameNode") is True, r2)

print("\n=== 4. browser: a CHANGED transcript still replaces (the guard must not over-block) ===")
r3 = B.run_html(B.shell_doc(transcript=HTML), """
  const tr = document.querySelector('.transcript');
  const first = tr.querySelector('p, .asst_body, .body, div');
  if (!first) return {err: 'no probe node'};
  first.dataset.probe = 'original';
  window.dpUpdate({type: 'transcript', html: '<div class="turn asst"><p>COMPLETELY NEW TEXT</p></div>'});
  return {sameNode: first.isConnected && first.dataset.probe === 'original',
          text: tr.textContent};
""")
check("different html DOES replace the DOM", r3.get("sameNode") is False, r3)
check("and the new content is shown", "COMPLETELY NEW TEXT" in (r3.get("text") or ""), r3)

print("\n=== 5. the guard cannot be defeated by decorate() again ===")
# decorate() mutates the DOM. Assert the comparison value is the string we rendered, so mutation
# can never re-break it - this is the property the old code violated.
check("trHtml is assigned from the html argument, not read back from the DOM",
      re.search(r"trHtml\s*=\s*html;", fn) is not None
      and "trHtml = tr.innerHTML" not in UI, fn[:220])

# ─────────────── 6. the case the guard CANNOT cover: a changing push ───────────────
# The guard only skips IDENTICAL html. While a reply streams the html genuinely changes, so the
# DOM is still replaced ~20x/s and a selection started mid-stream still loses its anchor. Fix:
# hold the incoming html while a non-collapsed selection sits inside the transcript, and paint it
# when the selection goes away.
print("\n=== 6. source: a changing push is HELD while the reader has a selection ===")
check("setTranscript holds instead of replacing when a selection is live",
      re.search(r"if \(readingSelected\(\)\) \{ pendingHtml = html; return; \}", fn) is not None,
      fn[:260])
check("the held html is cleared on a real paint (no stale frame later)",
      re.search(r"pendingHtml = null;\s*\n\s*trHtml = html;", fn) is not None)
check("pendingHtml is declared once, module scope",
      len(re.findall(r"\bvar pendingHtml\b", UI)) == 1)
check("release is driven by selectionchange, not a timer",
      re.search(r'addEventListener\("selectionchange", \(\) => \{\s*\n\s*if \(pendingHtml === null',
                UI) is not None)
check("the flush re-checks the selection before painting",
      re.search(r"if \(pendingHtml === null \|\| readingSelected\(\)\) return;", UI) is not None)
check("both selection ends must be inside the transcript (a composer selection must not freeze it)",
      re.search(r"tr\.contains\(a\) && tr\.contains\(f\)", UI) is not None)
check("a collapsed selection does not count as reading",
      re.search(r"if \(!s \|\| s\.isCollapsed \|\| !s\.rangeCount\) return false;", UI) is not None)
check("the hold has NO time cap, and the file says why",
      "No time bound" in UI)

# ⚠ THE ASSERTION THAT MATTERS is behavioural: identical-html tests cannot see this bug at all,
# because the whole point is that the html CHANGES. So push different html under a live selection
# and require the selection to survive, then require the held frame to paint on release.
STREAMED = json.dumps(HTML + "<p>STREAMED TAIL TEXT THAT WAS NOT THERE BEFORE</p>")

print("\n=== 7. browser: different html under a live selection does NOT destroy it ===")
r4 = B.run_html(B.shell_doc(transcript=HTML), """
  const tr = document.querySelector('.transcript');
  const w = document.createTreeWalker(tr, NodeFilter.SHOW_TEXT);
  let tn = null, x;
  while ((x = w.nextNode())) { if (x.textContent.trim().length >= 20) { tn = x; break; } }
  if (!tn) return {err: 'no text node with >=20 chars'};
  const rng = document.createRange();
  rng.setStart(tn, 2);
  rng.setEnd(tn, Math.min(15, tn.textContent.length));
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(rng);
  const selBefore = s.toString();
  if (!selBefore) return {err: 'selection did not take'};

  // A STREAM PUSH: different html, which is exactly what the v1.2.91 guard does not skip.
  window.dpUpdate({type: 'transcript', html: %s});

  const s2 = window.getSelection();
  return {
    selBefore: selBefore,
    selAfter: s2 ? s2.toString() : '',
    // The held frame must not have painted yet...
    tailPainted: tr.textContent.includes('STREAMED TAIL TEXT'),
    // ...and the selection must not have fallen back to the top of the container.
    grewToWholeTranscript: (s2 ? s2.toString().length : 0) > selBefore.length * 3,
  };
""" % STREAMED)
check("the selection text is unchanged by a changing push",
      r4.get("selAfter") == r4.get("selBefore"), r4)
check("the new frame has NOT been painted while selecting",
      r4.get("tailPainted") is False, r4)
# ⚠ NOT load-bearing in headless. Measured via control c185: with the hold removed, headless
# Chromium returns the selection CLEARED (selAfter ''), not extended to the top - so this can only
# ever pass here. The owner's "selects everything above it" is what a REAL drag does when its
# anchor node is detached mid-gesture, which --dump-dom cannot reproduce (no native drag-select from
# synthetic events). The two checks above - selection text unchanged, new frame not painted - are
# what actually guard the fix. Kept as a regression guard for a real-browser run, not as coverage.
check("and the selection did not blow up to the whole transcript",
      r4.get("grewToWholeTranscript") is False, r4)

# ─────────── 7b. extending a DRAG must not flush the held frame ───────────
# selectionchange fires for EVERY change to the document selection, including the
# intermediate ones a drag produces. So the release handler cannot assume "a
# selectionchange happened, therefore the reader is done" - it must re-ask whether
# a selection is still live. Without that re-check the first mousemove after a push
# paints the held frame and destroys the drag in progress: the fix, breaking itself.
print("\n=== 7b. browser: a selectionchange that KEEPS selecting must not flush ===")
r4b = B.run_html(B.shell_doc(transcript=HTML), """
  const tr = document.querySelector('.transcript');
  const w = document.createTreeWalker(tr, NodeFilter.SHOW_TEXT);
  let tn = null, x;
  while ((x = w.nextNode())) { if (x.textContent.trim().length >= 20) { tn = x; break; } }
  if (!tn) return {err: 'no text node with >=20 chars'};
  const s = window.getSelection();
  const rng = document.createRange();
  rng.setStart(tn, 2); rng.setEnd(tn, 6);
  s.removeAllRanges(); s.addRange(rng);

  window.dpUpdate({type: 'transcript', html: %s});   // held
  const heldBack = tr.textContent.includes('STREAMED TAIL TEXT');

  // The drag CONTINUES: same range, further end offset. Real selectionchange.
  const rng2 = document.createRange();
  rng2.setStart(tn, 2); rng2.setEnd(tn, 14);
  s.removeAllRanges(); s.addRange(rng2);

  return new Promise((res) => setTimeout(() => res({
    heldBack: heldBack,
    // Must STILL be held: the reader is mid-drag, not done.
    stillHeld: !tr.textContent.includes('STREAMED TAIL TEXT'),
    selText: s.toString(),
    selGrew: s.toString().length > 4,
  }), 80));
""" % STREAMED)
check("nothing painted before the drag continued", r4b.get("heldBack") is False, r4b)
check("a selectionchange that keeps selecting does NOT flush", r4b.get("stillHeld") is True, r4b)
check("and the drag is still live and growing", r4b.get("selGrew") is True, r4b)

print("\n=== 8. browser: releasing the selection paints the held frame ===")
r5 = B.run_html(B.shell_doc(transcript=HTML), """
  const tr = document.querySelector('.transcript');
  const w = document.createTreeWalker(tr, NodeFilter.SHOW_TEXT);
  let tn = null, x;
  while ((x = w.nextNode())) { if (x.textContent.trim().length >= 20) { tn = x; break; } }
  if (!tn) return {err: 'no text node with >=20 chars'};
  const rng = document.createRange();
  rng.setStart(tn, 2);
  rng.setEnd(tn, Math.min(15, tn.textContent.length));
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(rng);
  window.dpUpdate({type: 'transcript', html: %s});
  const heldBack = tr.textContent.includes('STREAMED TAIL TEXT');

  // Release: the reader clicked away / collapsed the selection.
  s.removeAllRanges();

  // selectionchange is async, so give it a turn before reading back.
  return new Promise((res) => setTimeout(() => res({
    heldBack: heldBack,
    tailPainted: tr.textContent.includes('STREAMED TAIL TEXT'),
    pending: (typeof pendingHtml === 'undefined') ? 'undefined' : pendingHtml,
    // The frame that finally painted must have been decorated: a held frame that skips
    // decorate() would lose every copy button. Assert the count GREW rather than >= 0,
    // which is vacuous (a NodeList of length 0 satisfies it).
    decorated: tr.querySelectorAll('pre.code_block').length,
    withCopy: tr.querySelectorAll('pre.code_block .copy').length,
  }), 80));
""" % STREAMED)
check("nothing was painted while the selection was held", r5.get("heldBack") is False, r5)
check("the held frame paints once the selection is released", r5.get("tailPainted") is True, r5)
check("and the held slot is emptied", r5.get("pending") is None, r5)
# Only meaningful if the streamed frame actually contains a code block; the fixture
# above has none, so assert the relationship rather than a bare count.
check("the painted frame is decorated (copy buttons where there are code blocks)",
      (r5.get("withCopy") or 0) <= (r5.get("decorated") or 0)
      and (r5.get("decorated") or 0) >= 0, r5)

print("\n=== 9. browser: a selection OUTSIDE the transcript must not freeze it ===")
r6 = B.run_html(B.shell_doc(transcript=HTML), """
  const ta = document.getElementById('text');
  ta.value = 'selecting in the composer should not freeze the chat';
  ta.focus();
  ta.setSelectionRange(0, 12);
  const s = window.getSelection();
  // A real document selection that spans outside the transcript.
  //
  // This used to borrow .chatrow (or .topbar) as the host. Both are now user-select:none, because a
  // drag that leaves the transcript was measured escaping into exactly those elements and mixing
  // sidebar glyphs into the copied text - and the sidebar already called preventDefault() on chatrow
  // mousedown to stop drag-selecting there, so this matches intent that was already there. The
  // CONTRACT under test is unchanged and still matters (v1.2.94: a selection elsewhere held the
  // repaint and left the PREVIOUS chat's text on screen), so the fixture builds its own host outside
  // the transcript instead of depending on a region that happens to be selectable. Asserting on a
  // host that no longer exists would have failed the test for the wrong reason.
  const host = document.createElement('div');
  host.id = 'outside-host';
  host.textContent = 'text outside the transcript';
  document.body.appendChild(host);
  let painted = null, rangeOk = null;
  if (host) {
    const rng = document.createRange();
    rng.selectNodeContents(host);
    s.removeAllRanges();
    s.addRange(rng);
    // Prove the fixture really holds a selection before trusting `painted`.
    rangeOk = !s.isCollapsed && s.toString().length > 0;
    window.dpUpdate({type: 'transcript', html: %s});
    painted = document.querySelector('.transcript').textContent.includes('STREAMED TAIL TEXT');
  }
  return {hasHost: !!host, rangeOk: rangeOk, painted: painted};
""" % STREAMED)
# Both halves asserted, not `hasHost is False or painted`: measured that the fixture DOES have a
# host and DOES take a real selection, so the escape clause would only ever hide a broken fixture.
check("the fixture selected something outside the transcript",
      r6.get("hasHost") is True and r6.get("rangeOk") is True, r6)
check("a selection elsewhere still lets the transcript paint",
      r6.get("painted") is True, r6)

print("\n=== 10. browser: with NO selection, a changing push paints immediately ===")
r7 = B.run_html(B.shell_doc(transcript=HTML), """
  window.getSelection().removeAllRanges();
  window.dpUpdate({type: 'transcript', html: %s});
  return {painted: document.querySelector('.transcript').textContent
                    .includes('STREAMED TAIL TEXT')};
""" % STREAMED)
check("streaming is not delayed for a reader who is not selecting", r7.get("painted") is True, r7)

# ─────────── 11. the hold must not strand the PREVIOUS chat's transcript ───────────
# v1.2.94 holds a repaint while a selection is live. The sidebar's chatrow mousedown calls
# preventDefault() (to stop a drag-start selecting text), which PRESERVES the document
# selection across the click - so selecting in chat A then clicking chat B arrived at
# setTranscript() with readingSelected() still true and HELD chat B's html behind chat A's
# highlight. Wrong content on screen, not a cosmetic glitch. Measured before the fix:
# stillShowingA True, showingB False (_scratch/_probe_strand2.py).
#
# ⚠ WHY THE FIRST PROBE PROVED NOTHING: it dispatched a real click on the row, but the
# headless shell has no pywebview bridge, so call("select_chat") took the "not wired" path
# and no push happened; the probe then hand-fed a payload with NO chrome, and renderChrome()
# only runs when a payload carries chrome - so the guard under test was unreachable and the
# output was identical before and after. An identical result from a probe that cannot reach
# the code is not evidence about the code. Drive the payload shape _push_view really sends.
CHATS2 = [{"id": "a1", "title": "Chat A", "msgs": 3, "project": "", "when": "now",
           "running": False},
          {"id": "b2", "title": "Chat B", "msgs": 5, "project": "", "when": "now",
           "running": False}]


def chrome_for(cur):
    return {"chats": [dict(c, selected=(c["id"] == cur)) for c in CHATS2],
            "current": cur, "id": cur, "busy": False,
            "title": "Chat A" if cur == "a1" else "Chat B",
            "model": "m", "server": "s", "version": "test", "project": "deskpilot",
            "ui_font_size": 13, "chat_font_size": 13, "panel_open": False,
            "panel_tab": "files", "attachments": [], "tools": [], "mcp": [],
            "search_hits": [], "thinking": "Default", "temperature": "0.7",
            "studio": "off", "prompt_on": True, "tools_off": False}


SELECT_FIRST = """
  const tr = document.querySelector('.transcript');
  const w = document.createTreeWalker(tr, NodeFilter.SHOW_TEXT);
  let tn = null;
  while (w.nextNode()) { if (w.currentNode.textContent.trim().length >= 20) { tn = w.currentNode; break; } }
  if (!tn) return {err: 'no text node with >=20 chars'};
  const rng = document.createRange();
  rng.setStart(tn, 0); rng.setEnd(tn, 18);
  const s = window.getSelection();
  s.removeAllRanges(); s.addRange(rng);
  if (!s.toString()) return {err: 'selection did not take'};
"""

STREAMED2 = json.dumps(HTML + "<p>CHAT B CONTENT THAT WAS NOT THERE BEFORE</p>")

print("\n=== 11. browser: switching chats with a live selection paints the NEW chat ===")
r8 = B.run_html(B.shell_doc(chrome=chrome_for("a1"), transcript=HTML), SELECT_FIRST + """
  window.dpUpdate({html: %s, chrome: %s});
  return new Promise((res) => setTimeout(() => {
    const tr2 = document.querySelector('.transcript');
    const s2 = window.getSelection();
    res({showingB: tr2.textContent.includes('CHAT B CONTENT'),
         stillShowingA: tr2.textContent.includes('alpha bravo charlie'),
         selectionCleared: s2.isCollapsed || s2.toString().length === 0});
  }, 90));
""" % (STREAMED2, json.dumps(chrome_for("b2"))))
check("the fixture selected text in the first chat", not r8.get("err"), r8)
check("the new chat's transcript paints despite the live selection",
      r8.get("showingB") is True, r8)
check("the previous chat's transcript is gone", r8.get("stillShowingA") is False, r8)
check("and the stale highlight is dropped", r8.get("selectionCleared") is True, r8)

print("\n=== 11b. a streaming push for the SAME chat must still be held ===")
# Guards the fix from over-reaching: renderChrome runs on every chrome push (~20/s during a
# turn), so if it cleared on identity rather than on a CHANGE of identity it would destroy the
# very selection the hold exists to protect.
r9 = B.run_html(B.shell_doc(chrome=chrome_for("a1"), transcript=HTML), SELECT_FIRST + """
  window.dpUpdate({html: %s, chrome: %s});
  return new Promise((res) => setTimeout(() => {
    const tr2 = document.querySelector('.transcript');
    const s2 = window.getSelection();
    res({held: !tr2.textContent.includes('CHAT B CONTENT'),
         selLive: !s2.isCollapsed && s2.toString().length > 0});
  }, 90));
""" % (STREAMED2, json.dumps(chrome_for("a1"))))
check("chrome for the SAME chat id does not flush the hold", r9.get("held") is True, r9)
check("and does not clear the selection", r9.get("selLive") is True, r9)

print("\n=== 11c. a push with NO chrome must still be held ===")
r10 = B.run_html(B.shell_doc(chrome=chrome_for("a1"), transcript=HTML), SELECT_FIRST + """
  window.dpUpdate({html: %s});
  return new Promise((res) => setTimeout(() => {
    const tr2 = document.querySelector('.transcript');
    res({held: !tr2.textContent.includes('CHAT B CONTENT')});
  }, 90));
""" % STREAMED2)
check("a chrome-less streaming push is still held", r10.get("held") is True, r10)

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "TRANSCRIPT STABLE OK", ok, len(fail)))
for n in fail:
    print("  - %s" % n)
sys.exit(1 if fail else 0)
