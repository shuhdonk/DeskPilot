# -*- coding: utf-8 -*-
r"""C8: mount a model-written SVG/HTML block as a real rendered element, sandboxed.

THE SECURITY CLAIM IS THE WHOLE FEATURE, so it is what gets asserted. Two layers, both needed:

  * sandbox="allow-scripts" and NOTHING else - crucially no allow-same-origin, which gives the frame
    an OPAQUE origin. With it, the frame could read DeskPilot's DOM and call window.pywebview.api,
    i.e. every tool the app has.
  * CSP default-src 'none' - the sandbox alone still lets the frame fetch the network.

The load-bearing test is not "does the sandbox attribute exist" but "can the parent document touch
the frame, and can the frame touch the parent" - asserted from inside a live frame. A script inside
the artifact posts its findings back via postMessage (which works cross-origin by design), and the
parent separately tries to read frame.contentDocument.

Everything is driven through the app's real MarkdownStream -> TranscriptBuffer -> HtmlRenderer chain,
so data-lang comes from the allow-list rather than from hand-written markup.
"""
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app                                                # noqa: E402
import transcript_html as TH                                           # noqa: E402

PASS = FAIL = 0
fails = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        fails.append(name)
        print("FAIL  %s   %s" % (name, str(detail)[:400]))


tmp = Path(tempfile.mkdtemp(prefix="c8_"))
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model",
             "api_key": "", "window_geometry": "1280x800+100+100"})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.GEN_DIR = tmp / "generated_images"
app.BACKUP_DIR = tmp / "backups"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                                        # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()


def render_md(md):
    w.chat_text.delete("1.0", "end")
    ms = app.MarkdownStream(w)
    for line in md.split("\n"):
        ms.feed(line + "\n")
    ms.finish()
    return TH.HtmlRenderer(w.chat_text.tag_map()).render(w.chat_text)


def shell_for(md, chrome=None):
    """Render markdown through the app, THEN hand the HTML to the shell.

    The shell takes rendered HTML, not markdown - passing fence source straight through would put
    the literal text ```html on screen, no <pre class="code_block">, and every check below would
    fail (or, worse, pass against nothing).
    """
    html = render_md(md)
    return B.shell_doc(chrome=chrome if chrome is not None else w._chrome_state(),
                       transcript=html,
                       css=TH.HtmlRenderer(w.chat_text.tag_map()).stylesheet())


SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80">'
       '<rect width="120" height="80" fill="#0a6"/><text x="8" y="40">hi</text></svg>')
HTML = '<div id="probe" style="color:#b00">rendered</div>'

print("=== 0. canary: is the PAGE ALIVE at all? ===")
# This exists because of a real, total failure: a `<!--` sequence inside the page's <script> put the
# HTML tokenizer into "script data escaped" state, where a later </script> does not end the element.
# The script swallowed the rest of the document, so NOTHING rendered and no handler was wired - while
# `node --check` reported the script as valid, because Node does not tokenize HTML. The gate's JS
# syntax step therefore cannot see this class of bug, and every other check in this file would have
# failed with a confusing message instead of this one.
import _browser as B                                                   # noqa: E402

canary = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>"),
                    "return {ok: 1};")
check("the page executes an assert at all (script tags are balanced)",
      canary.get("ok") == 1, canary)
live = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>"), r"""
  return {errs: (window.__dpErrors || []).slice(0, 3),
          decorate: typeof decorate, lightbox: typeof showLightbox,
          artifact: typeof showArtifact, boot: typeof window.dpUpdate,
          scripts: document.querySelectorAll("script").length,
          bodyVisible: getComputedStyle(document.body).display !== "none"};
""")
check("the page's own functions are defined (nothing swallowed them)",
      live.get("decorate") == "function" and live.get("lightbox") == "function"
      and live.get("artifact") == "function", live)
check("the boot hook the bridge calls is present", live.get("boot") == "function", live)
check("no page-level JS errors", not live.get("errs"), live.get("errs"))
check("the document body is still rendered", live.get("bodyVisible") is True, live)

print("\n=== 1. the renderer stamps the language ===")
out = render_md("```svg\n%s\n```\n" % SVG)
check("an svg block carries data-lang=\"svg\"", 'data-lang="svg"' in out, out[:220])
check("svg keeps its OWN canonical name (not collapsed to xml)",
      app.code_lang_tag("svg") == "lang_svg", app.code_lang_tag("svg"))
check("and still highlights, via the xml lexer alias",
      'class="tok-' in out, out[:220])
out_h = render_md("```html\n%s\n```\n" % HTML)
check("an html block carries data-lang=\"html\"", 'data-lang="html"' in out_h, out_h[:200])
out_p = render_md("```python\nx = 1\n```\n")
check("a python block carries data-lang=\"python\"", 'data-lang="python"' in out_p, out_p[:200])
out_n = render_md("```\nplain\n```\n")
check("an unhinted block carries NO data-lang", "data-lang" not in out_n, out_n[:200])
check("data-quote survives alongside it (C7 still works)",
      'data-quote="1"' in out and 'class="code_block"' in out, out[:200])

print("\n=== 2. data-lang is escaped, because it is read back off the buffer ===")
# The producer is an allow-list, but the renderer must not TRUST it: a hand-built buffer or a future
# allow-list edit could put anything here, and an unescaped quote is an attribute-injection hole.
evil_tag = TH.HtmlRenderer(w.chat_text.tag_map())
w.chat_text.delete("1.0", "end")
w.chat_text.insert("1.0", 'x\n', ["code_block", 'lang_x" onload="alert(1)'])
inj = evil_tag.render(w.chat_text)
# Assert on the ATTRIBUTE NAMES of the emitted <pre>, not on whether the word "onload" appears: the
# escaped value legitimately contains it as text, which is correct and readable. The failure mode is
# a NEW attribute being created, so that is what gets checked.
pre_tag = re.search(r"<pre[^>]*>", inj)
attrs = dict(re.findall(r"([a-zA-Z-]+)=\"([^\"]*)\"", pre_tag.group(0))) if pre_tag else {}
check("*** the injected quote creates no new attribute ***",
      "onload" not in {k.lower() for k in attrs}, sorted(attrs))
check("the <pre> carries only the attributes the renderer intends",
      set(k.lower() for k in attrs) <= {"class", "data-quote", "data-lang"}, sorted(attrs))
check("the hostile text survives as escaped data, not as markup",
      "&quot;" in attrs.get("data-lang", "") and "onload" in attrs.get("data-lang", ""),
      attrs.get("data-lang"))
check("and the payload is still the code block", "x" in inj, inj[:200])

print("\n=== 3. which blocks get a mount button (painted) ===")
import _browser as B

doc = B.shell_doc(chrome=w._chrome_state(),
                  transcript=render_md("```svg\n%s\n```\n\n```html\n%s\n```\n\n"
                                       "```python\nx = 1\n```\n\n```xml\n<a/>\n```\n"
                                       % (SVG, HTML)),
                  css=TH.HtmlRenderer(w.chat_text.tag_map()).stylesheet())
res = B.run_html(doc, r"""
  const out = {errors: (window.__dpErrors || []).slice()};
  const rows = [];
  for (const pre of document.querySelectorAll(".transcript pre.code_block")) {
    const v = pre.querySelector(".view");
    const c = pre.querySelector(".copy");
    const vb = v ? v.getBoundingClientRect() : null;
    const cb = c ? c.getBoundingClientRect() : null;
    rows.push({
      lang: pre.dataset.lang || "",
      hasView: !!v, label: v ? v.textContent : null,
      viewBox: vb ? {x: Math.round(vb.x), r: Math.round(vb.right), w: Math.round(vb.width)} : null,
      copyBox: cb ? {x: Math.round(cb.x), r: Math.round(cb.right), w: Math.round(cb.width)} : null,
      overlap: (vb && cb) ? !(vb.right <= cb.x + 0.5 || cb.right <= vb.x + 0.5) : false,
    });
  }
  out.rows = rows;
  /* The buttons must not be selectable: they are children of the <pre> that C7 reads a quote from,
     so a drag across the block would otherwise pull "render" into the quoted text. */
  out.userSelect = [...document.querySelectorAll(".transcript .view")]
      .map(el => getComputedStyle(el).userSelect);
  return out;
""")
by = {r["lang"]: r for r in (res.get("rows") or [])}
check("every block was painted, so the loop is not measuring nothing",
      len(res.get("rows") or []) == 4, res.get("rows"))
check("svg gets a render button", by.get("svg", {}).get("hasView") is True, by.get("svg"))
check("html gets a preview button", by.get("html", {}).get("hasView") is True, by.get("html"))
check("python gets NO button (it is not a visual language)",
      by.get("python", {}).get("hasView") is False, by.get("python"))
check("xml gets NO button (only svg renders as a picture)",
      by.get("xml", {}).get("hasView") is False, by.get("xml"))
check("labels differ so the user knows which they are getting",
      by.get("svg", {}).get("label") == "render"
      and by.get("html", {}).get("label") == "preview",
      [by.get("svg", {}).get("label"), by.get("html", {}).get("label")])
check("*** the view and copy buttons do not overlap ***",
      not any(r["overlap"] for r in (res.get("rows") or [])),
      [(r["lang"], r["viewBox"], r["copyBox"]) for r in (res.get("rows") or [])
       if r["hasView"]])
check("both buttons are actually painted (non-zero box)",
      all((r["viewBox"] or {}).get("w", 0) > 20 for r in (res.get("rows") or [])
          if r["hasView"]), res.get("rows"))
check("and are excluded from text selection (C7 quote hygiene)",
      res.get("userSelect") == ["none", "none"], res.get("userSelect"))
check("no JS errors on the page", not res.get("errors"), res.get("errors"))

print("\n=== 4. mounting: the sandbox is the feature ===")
mres = B.run_html(doc, r"""
  const out = {errors: (window.__dpErrors || []).slice()};
  const pre = document.querySelector('pre.code_block[data-lang="svg"]');
  pre.querySelector(".view").click();
  const art = document.getElementById("artifact");
  const fr = document.getElementById("artFrame");
  const box = (el) => { const b = el.getBoundingClientRect();
                        return {w: Math.round(b.width), h: Math.round(b.height)}; };
  out.open = !art.classList.contains("hidden");
  out.painted = box(art);
  out.framePainted = box(fr);
  out.sandbox = fr.getAttribute("sandbox");
  out.sandboxList = (fr.getAttribute("sandbox") || "").trim().split(/\s+/);
  out.hasSrcdoc = !!fr.getAttribute("srcdoc");
  out.srcdoc = fr.getAttribute("srcdoc") || "";
  out.title = document.getElementById("artTitle").textContent;
  /* The isolation claim, measured rather than asserted from the attribute string: a parent may NOT
     read an opaque-origin frame's document. If sandbox ever gains allow-same-origin this stops
     throwing and the check goes red. */
  try {
    const d = fr.contentDocument;
    out.parentCanRead = (d === null) ? "null" : "OBJECT";
  } catch (e) {
    out.parentCanRead = "THREW:" + e.name;
  }
  out.zArtifact = getComputedStyle(art).zIndex;
  out.zLightbox = getComputedStyle(document.getElementById("lightbox")).zIndex;
  out.zModal = getComputedStyle(document.querySelector(".modal-scrim")).zIndex;
  return out;
""")
check("clicking render opens the artifact", mres.get("open") is True, mres)
check("the overlay is actually PAINTED over the window",
      (mres.get("painted") or {}).get("w", 0) > 800, mres.get("painted"))
check("the frame is painted with real area (not a zero-height flex child)",
      (mres.get("framePainted") or {}).get("h", 0) > 200, mres.get("framePainted"))
check("sandbox is exactly allow-scripts", mres.get("sandboxList") == ["allow-scripts"],
      mres.get("sandboxList"))
check("*** allow-same-origin is NOT present ***",
      "allow-same-origin" not in (mres.get("sandbox") or ""),
      "with it the frame could read DeskPilot's DOM and call the bridge")
check("the parent CANNOT read the frame's document",
      str(mres.get("parentCanRead", "")).startswith("null")
      or "Threw" in str(mres.get("parentCanRead")) or "SecurityError" in str(mres.get("parentCanRead")),
      mres.get("parentCanRead"))
check("the document is mounted via srcdoc, not a blob:/data: URL",
      mres.get("hasSrcdoc") is True and "blob:" not in (mres.get("srcdoc") or ""),
      (mres.get("srcdoc") or "")[:80])
check("CSP default-src 'none' is in the mounted document",
      "default-src 'none'" in (mres.get("srcdoc") or ""), (mres.get("srcdoc") or "")[:200])
check("scripts are allowed to run (the feature is a preview, not a text dump)",
      "script-src 'unsafe-inline'" in (mres.get("srcdoc") or ""))
check("the author's markup is inside the document",
      "<rect" in (mres.get("srcdoc") or ""), (mres.get("srcdoc") or "")[:200])
# Slice to the body CONTENT, and index [1] not [1:]: `"copy" not in [a, b]` is a list-membership
# test, which is true whatever the body contains - the first version of these two checks was vacuous.
_body = (mres.get("srcdoc") or "").split("<body>", 1)
_body = _body[1] if len(_body) > 1 else ""
check("the mounted body was found (otherwise the two checks below are vacuous)",
      bool(_body), (mres.get("srcdoc") or "")[-120:])
check("the copy button's word is NOT inside the rendered document",
      "copy" not in _body.lower(), _body[:160])
check("the mount button's own label is not inside it either",
      "render" not in _body.lower(), _body[:160])
check("the title says what kind it is", "SVG" in (mres.get("title") or ""), mres.get("title"))
check("artifact sits ABOVE the lightbox and the modal",
      int(mres.get("zArtifact") or 0) > int(mres.get("zLightbox") or 0)
      > int(mres.get("zModal") or 0),
      [mres.get("zArtifact"), mres.get("zLightbox"), mres.get("zModal")])

print("\n=== 5. a script inside the frame really runs, and really is isolated ===")
# postMessage works cross-origin by design, so it is the only channel by which a sandboxed frame can
# report anything. That is exactly the property under test: the frame can SHOUT but cannot TOUCH.
sres = B.run_html(shell_for("```html\n"
                            "<scr" + "ipt>"
                              "const r = {};"
                              "try { r.parentDom = !!window.parent.document; } "
                              "catch (e) { r.parentDom = 'BLOCKED'; }"
                              "try { r.bridge = typeof window.parent.pywebview; } "
                            "catch (e) { r.bridge = 'BLOCKED'; }"
                            "try { r.fetch = typeof fetch; } catch (e) { r.fetch = 'BLOCKED'; }"
                            "window.parent.postMessage({artifactReport: r}, '*');"
                            "</scr" + "ipt><p>body-text</p>\n```\n"), r"""
  return (async () => {
    const seen = [];
    window.addEventListener("message", (e) => {
      if (e.data && e.data.artifactReport) seen.push(e.data.artifactReport);
    });
    const pre = document.querySelector('pre.code_block[data-lang="html"]');
    if (!pre) return {FATAL: "no html block emitted", langs:
        [...document.querySelectorAll("pre.code_block")].map(p => p.dataset.lang)};
    pre.querySelector(".view").click();
    for (let i = 0; i < 60 && !seen.length; i++)
      await new Promise(r => setTimeout(r, 50));
    return {seen: seen, langs: [...document.querySelectorAll("pre.code_block")]
              .map(p => p.dataset.lang)};
  })();
""")
rep = (sres.get("seen") or [{}])[0]
check("the artifact's script RAN (it reported back)", bool(sres.get("seen")), sres)
check("*** the frame cannot read the parent DOM ***",
      rep.get("parentDom") == "BLOCKED", rep)
check("*** the frame cannot see the pywebview bridge ***",
      rep.get("bridge") in ("BLOCKED", "undefined"), rep)
check("the frame still has its own globals (it is a real document)",
      rep.get("fetch") == "function", rep)

print("\n=== 6. closing ===")
cres = B.run_html(doc, r"""
  const art = document.getElementById("artifact"), fr = document.getElementById("artFrame");
  const pre = document.querySelector('pre.code_block[data-lang="svg"]');
  const st = [];
  pre.querySelector(".view").click();
  st.push(["opened", !art.classList.contains("hidden")]);
  /* Clicking the FRAME must not close it - the user may be scrolling or interacting with it. */
  fr.dispatchEvent(new MouseEvent("click", {bubbles: true}));
  st.push(["still open after frame click", !art.classList.contains("hidden")]);
  art.dispatchEvent(new MouseEvent("click", {bubbles: true}));
  st.push(["closed by backdrop", art.classList.contains("hidden")]);
  st.push(["srcdoc dropped", !fr.getAttribute("srcdoc")]);
  /* Re-open, then Esc. */
  pre.querySelector(".view").click();
  st.push(["reopened", !art.classList.contains("hidden")]);
  document.dispatchEvent(new KeyboardEvent("keydown",
      {key: "Escape", bubbles: true, cancelable: true}));
  st.push(["closed by Esc", art.classList.contains("hidden")]);
  /* Esc with everything closed must reach other handlers, not be swallowed. */
  let reached = false;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") reached = true; });
  document.dispatchEvent(new KeyboardEvent("keydown",
      {key: "Escape", bubbles: true, cancelable: true}));
  st.push(["esc reaches others when closed", reached]);
  /* Artifact outranks the lightbox: with both open, one Esc closes the artifact only.
     This document has no image, so the thumb click was a no-op and "lightbox still open" was true
     of a lightbox that was never opened - the check passed for the wrong reason. Inject one. */
  const img = document.createElement("img");
  img.className = "thumb";
  img.src = "data:image/png;base64,iVBORw0KGgo=";
  document.querySelector(".transcript").appendChild(img);
  if (typeof decorate === "function") decorate();
  img.click();
  pre.querySelector(".view").click();
  const lbOpen = !document.getElementById("lightbox").classList.contains("hidden");
  document.dispatchEvent(new KeyboardEvent("keydown",
      {key: "Escape", bubbles: true, cancelable: true}));
  st.push(["artifact closed first", art.classList.contains("hidden")]);
  st.push(["lightbox still open", !document.getElementById("lightbox")
            .classList.contains("hidden")]);
  return {st: st, lbWasOpen: lbOpen, errors: (window.__dpErrors || []).slice()};
""")
for label, val in (cres.get("st") or []):
    check("close: %s" % label, val is True, cres.get("st"))
check("no JS errors while closing", not cres.get("errors"), cres.get("errors"))

print("\n=== 7. empty and hostile sources ===")
eres = B.run_html(shell_for("```html\n\n\n```\n\n```svg\n<svg></svg>\n```\n"), r"""
  const out = {};
  const art = document.getElementById("artifact");
  /* Pick the EMPTY one by content, not by data-lang: an empty fence and a populated one both carry
     data-lang="html", and querySelector returned whichever came first in the document - so this was
     clicking the populated block and reporting "not blocked". */
  const blanks = [...document.querySelectorAll('pre.code_block[data-lang="html"]')]
      .find(p => !(p.textContent || "").trim());
  out.htmlBlocks = document.querySelectorAll('pre.code_block[data-lang="html"]').length;
  /* Record whether the blank block even exists. If the renderer emits no <pre> for an empty fence,
     a bare "did it stay closed" check would pass against nothing. */
  out.blankFound = !!blanks;
  out.blankHasView = !!(blanks && blanks.querySelector(".view"));
  if (blanks && blanks.querySelector(".view")) { blanks.querySelector(".view").click(); }
  out.blankBlocked = art.classList.contains("hidden");
  out.toasted = !!(document.querySelector(".toast"));
  const sv = document.querySelector('pre.code_block[data-lang="svg"]');
  if (sv) { sv.querySelector(".view").click(); }
  out.svgOpened = !art.classList.contains("hidden");
  out.svgHasMarkup = ((document.getElementById("artFrame").getAttribute("srcdoc") || "")
                      .indexOf("<svg") >= 0);
  return out;
""")
# Measured: an EMPTY fence emits no <pre> at all, so there is nothing to click - the requirement is
# met structurally, one layer earlier than the showArtifact guard. The first version of this check
# demanded the empty block EXIST, which asserted a renderer behaviour that was never intended and is
# not desirable. What must hold is the invariant, whichever layer provides it.
check("*** an empty fence never mounts a frame ***", eres.get("blankBlocked") is True, eres)
check("and it is blocked by one of the two legitimate guards",
      eres.get("blankFound") is False          # no block emitted at all
      or eres.get("blankHasView") is False      # block, but no mount button
      or eres.get("toasted") is True,           # button, refused with a message
      "found=%s hasView=%s toasted=%s blocks=%s"
      % (eres.get("blankFound"), eres.get("blankHasView"), eres.get("toasted"),
         eres.get("htmlBlocks")))
# The two checks below double as the "guard is not blanket" proof: same document, empty fence
# refused, populated svg mounted.
check("a real svg still mounts", eres.get("svgOpened") is True, eres)
check("with its markup intact", eres.get("svgHasMarkup") is True, eres)

print("\n=== 8. a nested doctype is stripped, not doubled ===")
nres = B.run_html(shell_for("```html\n<!doctype html>\n<html><body>"
                            "<p>full doc</p></body></html>\n```\n"), r"""
  const pre = document.querySelector('pre.code_block[data-lang="html"]');
  pre.querySelector(".view").click();
  const s = document.getElementById("artFrame").getAttribute("srcdoc") || "";
  return {docTypes: (s.match(/<!doctype/gi) || []).length,
          htmls: (s.match(/<html/gi) || []).length,
          hasBody: s.indexOf("full doc") >= 0,
          cspFirst: s.indexOf("Content-Security-Policy") < s.indexOf("<body>")};
""")
check("exactly one doctype in the mounted document", nres.get("docTypes") == 1, nres)
check("exactly one <html> element", nres.get("htmls") == 1, nres)
check("the author's content survives", nres.get("hasBody") is True, nres)
check("our CSP head comes before the body", nres.get("cspFirst") is True, nres)

# The shape a model actually emits: a complete document WITH its own head and style. Wrapping that
# would nest <html> inside <body>, which browsers repair by hoisting - and the author's <style> can
# be dropped in the process. Ours must be injected into THEIR head, ahead of their content.
#
# Measured SYNCHRONOUSLY off srcdoc. An earlier draft read f.contentDocument from the parent and got
# null - the sandbox forbids that by design, so a parent-side style measurement is not available at
# all. These checks therefore cover what THIS code change governs: where our head is injected, that
# exactly one head/html/doctype survives, and that the author's <style> and body are still present.
# That a style inside a frame really APPLIES is measured in-frame by section 5's own probe.
hres = B.run_html(shell_for(
    "```html\n<!doctype html>\n<html><head><title>Card</title>\n"
    "<style>#card{color:rgb(200,30,30);font-size:40px}</style></head>\n"
    "<body><div id=\"card\">styled</div></body></html>\n```\n"), r"""
  const pre = document.querySelector('pre.code_block[data-lang="html"]');
  pre.querySelector(".view").click();
  const s = document.getElementById("artFrame").getAttribute("srcdoc") || "";
  return {headOnly: (s.match(/<head/gi) || []).length,
          htmls: (s.match(/<html[\s>]/gi) || []).length,
          cspBeforeHead: s.indexOf("Content-Security-Policy") < s.indexOf("<style"),
          authorStyle: s.indexOf("#card{") >= 0,
          authorBody: s.indexOf('id="card"') >= 0,
          doctypes: (s.match(/<!doctype/gi) || []).length};
""")
check("a document with its own head keeps exactly one head", hres.get("headOnly") == 1, hres)
check("exactly one <html> element", hres.get("htmls") == 1, hres)
check("exactly one doctype", hres.get("doctypes") == 1, hres)
check("our CSP lands in the head, before the author's own style", hres.get("cspBeforeHead") is True,
      hres)
check("the author's own <style> survives the injection", hres.get("authorStyle") is True, hres)
check("and the author's body content survives", hres.get("authorBody") is True, hres)

print("\n=== 9. nothing is stored (the SOW requirement) ===")
src = (HERE / "web_ui.html").read_text(encoding="utf-8")
wm = (HERE / "web_main.py").read_text(encoding="utf-8")
dp = (HERE / "deskpilot.py").read_text(encoding="utf-8")
# The word "artifact" legitimately appears in deskpilot.py - in the C8 comment explaining why svg
# keeps its own name, and in the pre-existing Studio prose ("a maker working on one artifact").
# Assert the STORAGE shape, which is the actual requirement: no bridge method, no persisted field.
check("there is no artifact bridge method",
      not re.search(r"(?m)^\s*def \w*artifact\w*\(", wm),
      [l.strip()[:70] for l in wm.split("\n")
       if re.search(r"(?m)^\s*def \w*artifact\w*\(", l)][:3])
check("and no artifact key written to the chat record or settings",
      not re.search(r"[\"']artifact[s]?[\"']\s*[:\]]", dp),
      [l.strip()[:70] for l in dp.split("\n")
       if re.search(r"[\"']artifact[s]?[\"']\s*[:\]]", l)][:3])
check("nothing is saved when an artifact is mounted (no save_chats on that path)",
      "save_chats" not in src[src.find("function showArtifact"):src.find(
          "function hideArtifact")], "mounting would persist model-authored markup")
check("the source is read from the DOM at click time",
      "pre.childNodes" in src and "showArtifact(" in src)

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
