# -*- coding: utf-8 -*-
r"""C15: clicking a transcript image must show it larger.

THE REPORT (owner, 2026-11-11 ~03:05): "when you click on the image that was attached in the chat, it
should open up the image to view larger size, it does nothing when you click on it."

THE CAUSE WAS NOT A MISSING HANDLER. `web_ui.html` already wired every `img.thumb` to
`img.onclick = () => window.open(img.src, "_blank")`, and the CSS had said `cursor:zoom-in` since the
mockup - so the affordance promised a zoom and the click was silently swallowed. A pywebview window
has no tab to open into. Note what that means for testing: headless Chromium CANNOT reproduce this,
because there `window.open` really does open a tab. A browser test written against the broken build
would have passed. So the load-bearing check here is a spy proving `window.open` is no longer used,
plus painted geometry for the overlay.

The thumbnail is produced by the REAL path (`_insert_image_thumb` -> `_embed_pil_image` ->
TranscriptBuffer -> HtmlRenderer), not by hand-written markup, so the test cannot drift from what the
app emits.
"""
import base64
import io
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app                                                # noqa: E402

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


tmp = Path(tempfile.mkdtemp(prefix="c15_"))
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model",
             "api_key": "", "window_geometry": "1280x800+100+100"})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.GEN_DIR = tmp / "generated_images"   # without this, replay MIGRATES images into the real
                                         # workspace generated_images/ - a test must not write there
app.BACKUP_DIR = tmp / "backups"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                                        # noqa: E402
from transcript_html import HtmlRenderer                               # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
# The app builds its renderer early; mirror that order (a renderer built once and reused is the
# production shape, and _styles refreshes per render precisely so late-minted tags still get colour).
rend = HtmlRenderer(w.chat_text.tag_map())

print("=== 1. the real image path produces a clickable thumbnail ===")
png_path = tmp / "shot.png"
made_image = False
try:
    from PIL import Image
    im = Image.new("RGB", (900, 620), (30, 40, 60))
    for x in range(0, 900, 7):
        for y in range(0, 620, 11):
            im.putpixel((x, y), (200, 210, 220))
    im.save(png_path)
    made_image = True
except Exception as exc:                                               # noqa: BLE001
    print("   (PIL unavailable: %s)" % exc)
check("a real PNG was written to drive the app's own path", made_image, png_path)

if made_image:
    w._insert_image_thumb(str(png_path))
    html = rend.render(w.chat_text)
    check("the app embedded an image rather than a text fallback",
          "data:image" in html, html[:200])
    check("it is emitted as img.thumb", 'class="thumb"' in html, html[:200])
    check("with a data: URI (which is why a file-path opener could never have worked)",
          "src=\"data:image/png;base64," in html, html[:160])
    check("and carries the data-link marker the renderer uses for embeds",
          "data-link" in html, html[:200])
else:
    html = ('<img class="thumb" data-link="1" alt="shot" src="data:image/png;base64,'
            + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40).decode("ascii") + '">')

print("\n=== 2. the dead handler is gone from the source ===")
ui = (HERE / "web_ui.html").read_text(encoding="utf-8")
# The first version of this check searched the raw file and matched MY OWN COMMENT explaining the
# fix ("Was window.open(img.src, ...)"). Two things follow: assert on the wiring line, not on the
# whole file, and treat the browser spy below as the load-bearing proof rather than any grep.
thumb_wiring = re.search(r"img\.onclick\s*=[^\n]*", ui)
check("no window.open(...) on a transcript thumbnail",
      thumb_wiring is not None and "window.open" not in thumb_wiring.group(0),
      thumb_wiring.group(0)[:120] if thumb_wiring else "no img.onclick found")
stripped = re.sub(r"/\*[\s\S]*?\*/", " ", ui)
stripped = re.sub(r"(?m)^\s*//.*$", " ", stripped)
check("window.open survives nowhere in live code (comments excluded)",
      "window.open" not in stripped,
      [l.strip()[:90] for l in stripped.splitlines() if "window.open" in l][:3])
check("the thumb click routes to the lightbox",
      re.search(r"img\.onclick\s*=\s*\(\)\s*=>\s*showLightbox\(", ui) is not None,
      "not wired")
check("the CSS still promises a zoom (cursor:zoom-in)",
      re.search(r"img\.thumb\{[^}]*cursor:zoom-in", ui, re.S) is not None, "cursor lost")
check("and the overlay promises the way back out (cursor:zoom-out)",
      re.search(r"\.lightbox\{[^}]*cursor:zoom-out", ui, re.S) is not None, "no zoom-out cue")
check("the overlay markup exists in the page", 'id="lightbox"' in ui, "missing")
check("it starts hidden",
      re.search(r'<div class="lightbox hidden" id="lightbox">', ui) is not None,
      "would cover the chat on load")
# Anchors are the REAL markup tokens (probed, not remembered): the composer is class="composer-wrap"
# and there is no id="composer". A guessed anchor here raised ValueError and hid every later check.
check("it lives inside .transcript-wrap, like the modal scrim",
      ui.index('id="lightbox"') > ui.index('<div class="transcript-wrap">')
      and ui.index('id="lightbox"') < ui.index('<div class="composer-wrap">'),
      "position:absolute needs the right containing block or it covers the whole window")
check("it sits ABOVE the permission modal (40 vs 30)",
      re.search(r"\.lightbox\{[^}]*z-index:40", ui, re.S) is not None
      and re.search(r"\.modal-scrim\{[^}]*z-index:30", ui, re.S) is not None,
      "layering")
check("closing drops the src (a full screenshot decodes to megabytes)",
      'removeAttribute("src")' in ui, "memory would be held for the session")

print("\n=== 3. painted behaviour (headless Chromium) ===")
import _browser as B                                                   # noqa: E402

res = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript=html,
                             css=rend.stylesheet()), r"""
  const out = {errors: []};
  const lb = document.getElementById("lightbox");
  const big = document.getElementById("lb-img");
  const thumb = document.querySelector(".transcript img.thumb");
  out.hasThumb = !!thumb;
  out.wired = thumb ? thumb.dataset.wired === "1" : false;
  if (!thumb) return out;

  /* The spy is the check that would have caught the ORIGINAL bug. Headless Chromium opens a tab
     for window.open, so a test that only asked "did something happen?" passes on the broken build.
     Asserting the dead call is GONE is what pins the fix. */
  let opened = 0;
  const realOpen = window.open;
  window.open = function () { opened++; return null; };

  const painted = (el) => {
    const b = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {w: Math.round(b.width), h: Math.round(b.height),
            disp: cs.display, vis: cs.visibility, z: cs.zIndex, bg: cs.backgroundColor};
  };
  out.before = painted(lb);
  out.hiddenBefore = lb.classList.contains("hidden");

  thumb.click();
  out.openedAfterClick = opened;
  out.hiddenAfterClick = lb.classList.contains("hidden");
  out.after = painted(lb);
  out.bigPainted = painted(big);
  out.srcMatches = big.getAttribute("src") === thumb.getAttribute("src");
  out.altCarried = big.alt === (thumb.alt || "image");

  /* Clicking the image itself must NOT close it - you may be reading it. */
  big.click();
  out.stillOpenAfterImageClick = !lb.classList.contains("hidden");

  /* Backdrop closes. */
  lb.click();
  out.closedAfterBackdrop = lb.classList.contains("hidden");
  out.srcDropped = !big.getAttribute("src");

  /* Re-open, then Esc closes. */
  thumb.click();
  const re = !lb.classList.contains("hidden");
  document.dispatchEvent(new KeyboardEvent("keydown",
      {key: "Escape", bubbles: true, cancelable: true}));
  out.reopened = re;
  out.closedAfterEsc = lb.classList.contains("hidden");

  /* Esc with the lightbox CLOSED must not be swallowed: the quote popover's own Escape handler
     (bubble/capture on document, registered later) still has to see the key. */
  let sawEscElsewhere = false;
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") sawEscElsewhere = true;
  });
  document.dispatchEvent(new KeyboardEvent("keydown",
      {key: "Escape", bubbles: true, cancelable: true}));
  out.escReachesOthers = sawEscElsewhere;

  /* A second image, and clicking it again after closing, must still work (no latch). */
  thumb.click();
  out.reopensAfterClose = !lb.classList.contains("hidden");
  lb.click();

  window.open = realOpen;
  return out;
""")

check("the page contains the app's thumbnail", res.get("hasThumb") is True, res)
check("and decorate() wired it", res.get("wired") is True,
      "if decorate never ran, every check below would be vacuous")
check("the overlay starts hidden", res.get("hiddenBefore") is True, res.get("hiddenBefore"))
check("clicking the thumbnail does NOT call window.open",
      res.get("openedAfterClick") == 0,
      "%s call(s) - the dead code path is back" % res.get("openedAfterClick"))
check("clicking the thumbnail OPENS the overlay", res.get("hiddenAfterClick") is False,
      res.get("hiddenAfterClick"))

af = res.get("after") or {}
check("the overlay is actually PAINTED (a box, not display:contents)",
      af.get("w", 0) > 300 and af.get("h", 0) > 200 and af.get("disp") == "flex", af)
check("its backdrop is opaque enough to read the image against",
      (af.get("bg") or "").startswith("rgba(") and
      float(re.findall(r"[\d.]+", af.get("bg") or "")[3] or 0) >= 0.5, af.get("bg"))
bp = res.get("bigPainted") or {}
check("the enlarged image is bigger than the thumbnail",
      bp.get("w", 0) > 200 and bp.get("h", 0) > 120, bp)
check("it shows the SAME source the thumbnail holds at first (opens instantly, then upgrades)",
      res.get("srcMatches") is True, res.get("srcMatches"))
check("the alt text is carried across", res.get("altCarried") is True, res.get("altCarried"))
check("clicking the enlarged image does NOT close it",
      res.get("stillOpenAfterImageClick") is True, res.get("stillOpenAfterImageClick"))
check("clicking the backdrop closes it", res.get("closedAfterBackdrop") is True,
      res.get("closedAfterBackdrop"))
check("closing drops the decoded image", res.get("srcDropped") is True, res.get("srcDropped"))
check("it can be reopened", res.get("reopened") is True, res.get("reopened"))
check("Esc closes it", res.get("closedAfterEsc") is True, res.get("closedAfterEsc"))
check("a CLOSED overlay does not swallow Esc from other handlers",
      res.get("escReachesOthers") is True, res.get("escReachesOthers"))
check("and it works repeatedly (the handler does not latch)",
      res.get("reopensAfterClose") is True, res.get("reopensAfterClose"))

print("\n=== 4. the enlarged image must fit, not overflow ===")
fit = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript=html,
                             css=rend.stylesheet()), r"""
  const lb = document.getElementById("lightbox");
  const big = document.getElementById("lb-img");
  document.querySelector(".transcript img.thumb").click();
  const L = lb.getBoundingClientRect(), B = big.getBoundingClientRect();
  const cs = getComputedStyle(big);
  return {
    fitsW: B.width <= L.width + 1, fitsH: B.height <= L.height + 1,
    insideTop: B.top >= L.top - 1, insideBottom: B.bottom <= L.bottom + 1,
    maxW: cs.maxWidth, maxH: cs.maxHeight,
    centered: Math.abs((B.top + B.height / 2) - (L.top + L.height / 2)) < 3,
  };
""")
check("the enlarged image fits the pane horizontally", fit.get("fitsW") is True, fit)
check("and vertically (a tall screenshot must not push past the pane)",
      fit.get("fitsH") is True, fit)
check("it is vertically centred", fit.get("centered") is True, fit)
check("the cap is a percentage, not a pixel literal (so it scales with --fs and window size)",
      fit.get("maxH") == "100%" and fit.get("maxW") == "100%", fit)

print("\n=== 5. it works in the light theme too ===")
lt = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript=html,
                            css=rend.stylesheet()), r"""
  document.documentElement.setAttribute("data-theme", "light");
  document.querySelector(".transcript img.thumb").click();
  const lb = document.getElementById("lightbox");
  const cs = getComputedStyle(lb);
  const hint = lb.querySelector(".lb-hint");
  const hcs = hint ? getComputedStyle(hint) : null;
  const box = hint ? hint.getBoundingClientRect() : null;
  return {open: !lb.classList.contains("hidden"), bg: cs.backgroundColor,
          hintColor: hcs ? hcs.color : null, hintBg: hcs ? hcs.backgroundColor : null,
          hintW: box ? Math.round(box.width) : 0};
""")
check("the overlay opens in the light theme", lt.get("open") is True, lt)
check("the backdrop stays dark in the light theme (an image needs a dark surround)",
      (lt.get("bg") or "").startswith("rgba(0, 0, 0"), lt.get("bg"))
check("the hint is painted, not clipped away", (lt.get("hintW") or 0) > 40, lt)

print("\n=== 6. the owner's actual complaint: it must be BIGGER, not the same size ===")
# Round 1 of this feature shipped an overlay that faithfully displayed the embedded image - and the
# embedded image is a 400px THUMBNAIL (`img.thumbnail((THUMB_MAX_DIM, THUMB_MAX_DIM))` runs before
# encoding). Enlarging the element recovers pixels that were never in the bytes, so the owner saw
# "the exact same size as in the chat window". No amount of CSS could fix that; the fix is to fetch
# the original. So the load-bearing check here is PAINTED GEOMETRY after the async swap, not whether
# an overlay appeared - round 1 proved an overlay can appear and still be useless.
big_path = tmp / "original.png"
full_uri = None
if made_image:
    from PIL import Image
    Image.new("RGB", (1400, 950), (12, 90, 60)).save(big_path)
    raw = big_path.read_bytes()
    full_uri = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    check("a genuinely larger original was written (1400x950)", len(raw) > 2000, len(raw))

    # The app's own resolver, driven through the real record list.
    w._image_thumbs.append(("data:image/png;base64,xx", "1.0", str(big_path)))
    got = w._image_full_uri(str(big_path))
    check("_image_full_uri returns a data URI for an allow-listed path",
          isinstance(got, str) and got.startswith("data:image/png;base64,"),
          (got or "")[:60])
    check("and it is the ORIGINAL, byte for byte (no re-encode, no quality loss)",
          base64.b64decode(got.split(",", 1)[1]) == raw,
          "%d vs %d bytes" % (len(base64.b64decode(got.split(",", 1)[1])), len(raw)))
    check("a path that was NEVER embedded is refused, not read",
          w._image_full_uri(str(tmp / "deskpilot_settings.json")) is None,
          "this is a bridge method the page can call with any string - it must not be a file reader")
    check("a deleted original yields None (the thumbnail is all that is left)",
          w._image_full_uri(str(tmp / "gone.png")) is None)
    check("an empty path yields None", w._image_full_uri("") is None)
    check("and the resolver is reachable from the bridge",
          hasattr(web_main.Api, "image_full"), "no Api.image_full")
    br = web_main.Api(w).image_full(str(big_path))
    check("the bridge wraps it as {uri: ...} for the page",
          isinstance(br, dict) and str(br.get("uri", "")).startswith("data:image/png"), br)
    check("the bridge never raises for a refused path",
          web_main.Api(w).image_full("C:/Windows/win.ini") == {"uri": ""},
          web_main.Api(w).image_full("C:/Windows/win.ini"))

    # The renderer must carry the path to the page, or the page cannot ask.
    w._insert_image_thumb(str(big_path))
    html2 = rend.render(w.chat_text)
    check("the renderer emits data-full with the original's path",
          ('data-full="%s"' % str(big_path).replace("&", "&amp;").replace('"', "&quot;")) in html2,
          re.findall(r'data-full="[^"]*"', html2)[:2])
    check("and the thumbnail src is still the small embed (transcript stays light)",
          html2.count("data:image/png;base64,") >= 2, "embeds missing")

    big_b64 = full_uri.split(",", 1)[1]
    geo = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript=html2,
                                 css=rend.stylesheet()), r"""
      /* The writer wraps this body in a NON-async function, so a top-level `await` is a
         SyntaxError. Return an async IIFE instead: the writer detects `.then` and awaits it. */
      return (async () => {
      /* Stage the app's answer BEFORE the click: the fetch is async and the stub reads this. */
      window.__dpResponses = {image_full: {uri: "data:image/png;base64," + "%s"}};
      const lb = document.getElementById("lightbox");
      const big = document.getElementById("lb-img");
      /* The LAST thumb: section 1 embedded shot.png, so the first one's data-full is a different
         file and this section would have asserted about the wrong image. Spread first - NodeList
         has no .slice (this threw in the browser rather than failing a check). */
      const thumb = [...document.querySelectorAll(".transcript img.thumb")].pop();
      const box = (el) => { const b = el.getBoundingClientRect();
                            return {w: Math.round(b.width), h: Math.round(b.height)}; };
      const t = box(thumb);
      thumb.click();
      const openedWith = box(big);
      const asked = (window.__calls || []).filter(c => c[0] === "image_full").length;
      /* Poll WITH await, never with a busy while-loop: a synchronous spin blocks the event loop, so
         the promise that carries the swap could never resolve and this would time out on correct
         code. Fixed sleep would instead be a guess about machine speed. */
      for (let i = 0; i < 40 && !(big.naturalWidth > 400); i++)
        await new Promise(r => setTimeout(r, 50));
      await new Promise(r => setTimeout(r, 60));
      const after = box(big);
      const hint = document.querySelector("#lightbox .lb-hint");
      return {
        thumb: t, openedWith: openedWith, after: after,
        natural: big.naturalWidth, naturalH: big.naturalHeight,
        asked: asked, open: !lb.classList.contains("hidden"),
        hint: hint ? hint.textContent : null,
        dataFull: thumb.dataset.full || "",
        coverW: Math.round(lb.getBoundingClientRect().width),
        coverH: Math.round(lb.getBoundingClientRect().height),
      };
      })();
    """ % big_b64)

    check("the page ASKED the app for the original", geo.get("asked", 0) >= 1, geo.get("asked"))
    check("it asked with the real path, not the data URI",
          (geo.get("dataFull") or "").endswith("original.png"), geo.get("dataFull"))
    check("the overlay opens on the thumbnail immediately (no blank wait)",
          geo.get("open") is True and (geo.get("openedWith") or {}).get("w", 0) > 0, geo)
    check("the displayed image is the ORIGINAL's pixel size, not the 400px embed",
          geo.get("natural") == 1400 and geo.get("naturalH") == 950,
          "naturalWidth %sx%s" % (geo.get("natural"), geo.get("naturalH")))
    tb_, af_ = geo.get("thumb") or {}, geo.get("after") or {}
    # Always printed: the owner's complaint is about SIZE, so the numbers belong in the log, not
    # only in a failure message. A passing check that never shows its measurement is hard to trust.
    print("   MEASURED  in-chat thumbnail %sx%s  ->  shown %sx%s  (original %sx%s)"
          % (tb_.get("w"), tb_.get("h"), af_.get("w"), af_.get("h"),
             geo.get("natural"), geo.get("naturalH")))
    check("*** PAINTED SIZE IS LARGER THAN THE IN-CHAT THUMBNAIL ***",
          af_.get("w", 0) > tb_.get("w", 0) and af_.get("h", 0) > tb_.get("h", 0),
          "thumb %sx%s -> shown %sx%s  (this IS the reported defect)"
          % (tb_.get("w"), tb_.get("h"), af_.get("w"), af_.get("h")))
    # "Larger" has to mean MEANINGFULLY larger. The first fix was technically bigger (604 vs 402) and
    # still read as broken to the owner, because it was capped by the transcript pane. Assert a
    # multiple, so a fix that gains 10% cannot pass.
    check("it is at least 1.8x the thumbnail's width, not marginally larger",
          tb_.get("w", 0) > 0 and af_.get("w", 0) >= 1.8 * tb_.get("w", 0),
          "%.2fx" % ((af_.get("w", 0) / tb_["w"]) if tb_.get("w") else 0))
    check("the viewer covers the VIEWPORT, not just the transcript pane",
          (geo.get("coverW") or 0) >= 1100,
          "overlay %sx%s in a 1200x900 window - pane-scoped would be ~644 wide" %
          (geo.get("coverW"), geo.get("coverH")))
    check("the hint stops saying 'loading' once the original is in",
          "loading" not in (geo.get("hint") or ""), geo.get("hint"))

    # With nothing behind the thumbnail, the page must SAY so rather than silently re-show the same
    # pixels - the failure mode the owner just reported, made visible instead of invisible.
    nofull = B.run_html(B.shell_doc(chrome=w._chrome_state(),
                                    # Blank EVERY data-full with a regex: string-replacing the known
                                    # path silently no-ops if the escaping ever differs, and the test
                                    # would then measure the WITH-original path and fail confusingly.
                                    transcript=re.sub(r'data-full="[^"]*"', 'data-full=""', html2),
                                    css=rend.stylesheet()), r"""
      const thumb = [...document.querySelectorAll(".transcript img.thumb")].pop();
      thumb.click();
      const hint = document.querySelector("#lightbox .lb-hint");
      const asked = (window.__calls || []).filter(c => c[0] === "image_full").length;
      return {hint: hint ? hint.textContent : null, asked: asked,
              open: !document.getElementById("lightbox").classList.contains("hidden")};
    """)
    check("with no original available it says so plainly",
          "no larger copy" in (nofull.get("hint") or ""), nofull)
    check("and it does not bother asking the app", nofull.get("asked") == 0, nofull)
else:
    check("PIL is required to prove the size fix", False, "skipped section 6")

print("\n=== 7. an INLINE attachment - the composer's shape, and the case that was still broken ===")
# A composer attachment is stored as {"type": "image_url", "image_url": {"url": "data:..."}} with NO
# file path (verified against the live store: a 525 KB inline JPEG). So the file-based half of this
# feature could never help it, and the owner's "nope" came from exactly here. Everything below drives
# render_user_message, the path the app actually takes - not a hand-made <img>.
if made_image:
    from PIL import Image
    orig_buf = io.BytesIO()
    Image.new("RGB", (1600, 1100), (10, 60, 120)).save(orig_buf, format="JPEG", quality=92)
    orig_uri = "data:image/jpeg;base64," + base64.b64encode(orig_buf.getvalue()).decode("ascii")
    # (replaced below by a dimension-based premise check)

    w.chat_text.delete("1.0", "end")
    w._image_thumbs.clear()
    w.render_user_message([{"type": "text", "text": "just attaching as a test"},
                           {"type": "image_url", "image_url": {"url": orig_uri}}])
    html3 = rend.render(w.chat_text)
    tags3 = re.findall(r"<img[^>]*>", html3)

    # THE REGRESSION GUARD. render_user_message now passes full_uri= to _embed_pil_image, and the
    # WEB override had to grow the same parameter. An override that drops it raises TypeError, which
    # the caller's `except` swallows into the "Image attached" text line - so the image would simply
    # stop appearing, and no other check in this file would notice.
    check("an inline attachment still RENDERS as an image (override signature intact)",
          len(tags3) == 1, "%d <img> tag(s); the fallback text line means a swallowed TypeError"
          % len(tags3))
    check("and the fallback line is absent", "Image attached" not in html3, html3[:160])

    # THE PREMISE, measured rather than assumed: the embed really did lose pixels. An earlier draft
    # asserted `len(orig_uri) > 60_000`, which failed on CORRECT code because a flat test JPEG
    # compresses to ~28 KB - a byte count is the wrong unit for "is there more to see". Dimensions
    # are the right unit, and this is what makes the rest of the section mean anything.
    embed_src = (re.findall(r'src="([^"]*)"', tags3[0]) or [""])[0] if tags3 else ""
    try:
        embed_img = Image.open(io.BytesIO(base64.b64decode(embed_src.split(",", 1)[1])))
        embed_w, embed_h = embed_img.size
    except Exception as exc:                                           # noqa: BLE001
        embed_w = embed_h = 0
        print("   (could not decode the embed: %s)" % exc)
    check("the embed really is capped at THUMB_MAX_DIM while the original is 1600px wide",
          embed_w == app.THUMB_MAX_DIM and embed_h < 1100,
          "embed %sx%s vs original 1600x1100 - if these matched there would be nothing to recover"
          % (embed_w, embed_h))

    tok = (re.findall(r'data-full="([^"]*)"', tags3[0]) or [""])[0] if tags3 else ""
    check("data-full carries a token, not an empty string",
          tok.startswith("img:"), repr(tok))
    check("the token is short enough to sit in the DOM (the bytes must NOT)",
          0 < len(tok) < 40, len(tok))
    got = w._image_full_uri(tok)
    check("the token resolves to the ORIGINAL, byte for byte",
          isinstance(got, str) and got == orig_uri,
          "None" if got is None else "%d vs %d chars" % (len(got), len(orig_uri)))
    check("the resolved original decodes to the FULL 1600x1100, not the capped embed",
          got is not None
          and Image.open(io.BytesIO(base64.b64decode(got.split(",", 1)[1]))).size == (1600, 1100),
          "None" if got is None else Image.open(
              io.BytesIO(base64.b64decode(got.split(",", 1)[1]))).size)
    check("an unknown token yields None, not an exception",
          w._image_full_uri("img:deadbeefdeadbeef") is None)
    check("the cache is bounded (a long session cannot grow it without limit)",
          len(w._image_full) <= app.FULL_IMAGE_CACHE_MAX, len(w._image_full))
    for k in range(app.FULL_IMAGE_CACHE_MAX + 8):
        w._remember_image_full("data:image/png;base64,%d" % k)
    check("and stays bounded after %d more inserts"
          % (app.FULL_IMAGE_CACHE_MAX + 8),
          len(w._image_full) == app.FULL_IMAGE_CACHE_MAX, len(w._image_full))
    check("the oldest entry is evicted once the cap is passed (the cache is genuinely bounded)",
          w._image_full_uri(tok) is None, "the original should have been dropped as the oldest")

    # End to end: click the inline thumbnail, get the full bytes back, painted larger.
    geo3 = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript=html3,
                                  css=rend.stylesheet()), r"""
      return (async () => {
        window.__dpResponses = {image_full: {uri: "%s"}};
        const big = document.getElementById("lb-img");
        const thumb = [...document.querySelectorAll(".transcript img.thumb")].pop();
        const box = (el) => { const b = el.getBoundingClientRect();
                              return {w: Math.round(b.width), h: Math.round(b.height)}; };
        const t = box(thumb);
        thumb.click();
        for (let i = 0; i < 40 && !(big.naturalWidth > 400); i++)
          await new Promise(r => setTimeout(r, 50));
        await new Promise(r => setTimeout(r, 60));
        const a = box(big);
        const hint = document.querySelector("#lightbox .lb-hint");
        return {thumb: t, after: a, natural: big.naturalWidth,
                asked: (window.__calls || []).filter(c => c[0] === "image_full").length,
                askedWithToken: (((window.__calls || []).find(c => c[0] === "image_full") || [0, [""]])[1][0] || "").startsWith("img:"),
                hint: hint ? hint.textContent : null};
      })();
    """ % orig_uri)
    check("the inline thumbnail ASKS for the original, using its token",
          geo3.get("asked", 0) == 1 and geo3.get("askedWithToken") is True, geo3)
    check("the inline image displays at its ORIGINAL pixel size",
          geo3.get("natural") == 1600, geo3.get("natural"))
    t3, a3 = geo3.get("thumb") or {}, geo3.get("after") or {}
    check("*** THE INLINE CASE IS NOW MEASURABLY LARGER ***",
          t3.get("w", 0) > 0 and a3.get("w", 0) >= 1.8 * t3.get("w", 0),
          "thumb %sx%s -> shown %sx%s" % (t3.get("w"), t3.get("h"), a3.get("w"), a3.get("h")))
    print("   MEASURED (inline attachment)  %sx%s -> %sx%s  (original 1600x1100)"
          % (t3.get("w"), t3.get("h"), a3.get("w"), a3.get("h")))
    check("the hint does not claim 'no larger copy' for an inline attachment",
          "no larger copy" not in (geo3.get("hint") or ""), geo3.get("hint"))

    # ── the path the owner is ACTUALLY on: save, restart, open the chat, click.
    # Round 3 happened because every check here drove a live render. A replay rebuilds the
    # transcript from the stored message, so the token has to be re-minted at replay time - and
    # nothing above proves that happens. A fresh instance is equivalent to a fresh process here:
    # _image_full lives on the instance (set in _init_state), so a new app starts with an empty
    # cache exactly as a new process would.
    replay_cid = w.chats["order"][0]
    w.chats["chats"][replay_cid]["messages"] = [
        {"role": "user", "content": [
            {"type": "text", "text": "just attaching as a test"},
            {"type": "image_url", "image_url": {"url": orig_uri}},
        ]},
    ]
    app.save_chats(w.chats)
    w2 = web_main.WebApp()
    try:
        w2.load_chat(replay_cid)
        # A renderer built from w2's OWN tag map. Reusing `rend` (built from w's) would render the
        # replay through another instance's tag table and could pass on stale styling.
        html4 = HtmlRenderer(w2.chat_text.tag_map()).render(w2.chat_text)
        tags4 = re.findall(r"<img[^>]*>", html4)
        check("after a restart the attachment still renders as an image", len(tags4) == 1,
              "%d tag(s)" % len(tags4))
        tok4 = (re.findall(r'data-full="([^"]*)"', tags4[0]) or [""])[0] if tags4 else ""
        # What the handle IS depends on the path taken, and guessing it produced three false
        # failures: a live render has no file so it gets an "img:..." token, while a REPLAY
        # migrates the inline image to generated_images/attach_migrated_*.jpg first, so data-full
        # is a real path and the bytes are a re-encode, not the identical URI. The invariant the
        # feature actually promises is handle-independent: the handle resolves to a full-size image.
        check("the replayed transcript carries a non-empty handle", bool(tok4), repr(tok4[:40]))
        got4 = w2._image_full_uri(tok4) if tok4 else None
        check("and it resolves to SOMETHING after the restart", got4 is not None,
              "None - the viewer would show the 400px embed, i.e. the reported bug")
        size4 = None
        if got4:
            size4 = Image.open(io.BytesIO(base64.b64decode(got4.split(",", 1)[1]))).size
        check("*** the resolved image is FULL SIZE after a restart, not the 400px embed ***",
              size4 is not None and size4[0] > app.THUMB_MAX_DIM,
              "resolved %s vs cap %d (handle was %s)"
              % (size4, app.THUMB_MAX_DIM,
                 "token" if tok4.startswith("img:") else "path"))
        print("   REPLAY  handle=%s  resolved=%s" % (
            "token" if tok4.startswith("img:") else "migrated path", size4))
        # And the token route still works cold, which is the live-render case.
        check("a cold instance resolves a token it minted itself",
              w2._image_full_uri(w2._remember_image_full(orig_uri)) == orig_uri)
    finally:
        w2._closed = True
else:
    check("PIL is required for the inline-attachment checks", False, "skipped section 7")

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
