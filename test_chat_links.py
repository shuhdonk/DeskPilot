# -*- coding: utf-8 -*-
"""Chat links: a URL in the transcript must be clickable, and only http(s) may open.

Three layers, each with its own failure mode, so each is asserted separately:

  renderer  transcript_html derives the href from the span text (the app inserts the
            URL itself as the text of a `link`-tagged run - the ONE site that applies
            the tag, so there is no markdown label-vs-URL case). A non-http(s) span is
            never turned into a link at all.
  page      a DELEGATED click handler on #transcript prevents the default and forwards
            to Api.open_url. Delegation is load-bearing: an <a href> whose click is not
            prevented makes WebView2 navigate the whole window away from the transcript.
  app       DeskpilotApp._open_url re-checks the scheme at the one point that reaches
            the OS, and BOTH shells call it, so the guard cannot drift.

Run:  py -3 test_chat_links.py
"""
import io
import re
import sys
import pathlib

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  PASS  %s" % name)
    else:
        fail += 1
        print("  FAIL  %s   %s" % (name, str(extra)[:300]))


import deskpilot as app                                       # noqa: E402
import transcript_buffer as tb                                # noqa: E402
import transcript_html as th                                  # noqa: E402

app.MarkdownStream._avail_chars = lambda self: 90

URL = ("https://www.reddit.com/r/LocalLLaMA/comments/1xv2jst/4xr9700_exl3_hwsw_tips_"
       "ds41f_225bpw_pp_61k_c1/")


def render_text(text):
    """Render through the app's OWN MarkdownStream, the way a real message arrives.

    A raw buf.insert() does NOT run the URL tagger, so it produces no `link` tag and
    the assertion below would pass on a renderer that was never given a link to make.
    """
    class FakeApp:
        def __init__(self):
            self._links = {}
            self.chat_text = None

    a = FakeApp()
    buf = tb.TranscriptBuffer(app=a)
    a.chat_text = buf
    ms = app.MarkdownStream(a)
    ms.feed(text)
    ms.finish()
    out = th.HtmlRenderer(buf.tag_map()).render(buf)
    html = out["html"] if isinstance(out, dict) else out
    return html, buf, a


print("=== 1. the renderer makes a real anchor ===")
html, buf, fapp = render_text("Look at " + URL + " for the speeds.")
check("an <a> is emitted", "<a " in html, html[:400])
check("its href is the URL itself", 'href="%s"' % URL in html, html[:400])
check("it carries data-link=1 (what the page listens for)",
      'data-link="1"' in html, html[:400])
check("the visible text is still the URL", URL in html)
check("the app's own link registry was populated (Tk parity)",
      len(fapp._links) >= 1, fapp._links)

print("\n=== 2. what must NOT become a link ===")
html2, _, _ = render_text("Bad: javascript:alert(1) and file:///C:/Windows/system32/calc.exe")
check("no href=javascript:", 'href="javascript:' not in html2, html2[:400])
check("no href=file:", 'href="file:' not in html2, html2[:400])
check("and the words are still shown as text", "javascript:alert(1)" in html2)

html3, _, _ = render_text("```\ncurl https://in-a-code-block.test/x\n```")
check("a URL inside a code block stays text",
      '<a href="https://in-a-code-block.test' not in html3, html3[:500])
check("and the code block still renders", "<pre" in html3, html3[:300])

print("\n=== 3. href is escaped, so a quote cannot break out ===")
evil = 'https://x.test/a"onerror="alert(1)'
html4, _, _ = render_text("see " + evil)
check("a quote in a URL is escaped, not emitted raw",
      'href="https://x.test/a"onerror' not in html4, html4[:500])
check("the escaped form is what ships", "&quot;" in html4 or "&#34;" in html4, html4[:500])

print("\n=== 4. the app-side guard, at the point that reaches the OS ===")


class GuardApp:
    """Just the surface _open_url touches, so the guard is tested without a UI.

    OPENABLE_URL_RE is taken from the REAL class rather than restated here: a copy
    would let the test pass while the shipped allowlist was being loosened.
    """
    OPENABLE_URL_RE = app.OPENABLE_URL_RE

    def __init__(self):
        self.errors = []
        self.status = []

    def render_error(self, m):
        self.errors.append(m)

    def _set_status(self, m):
        self.status.append(m)


import webbrowser                                             # noqa: E402
real_open = webbrowser.open
opened = []
webbrowser.open = lambda u, *a, **k: (opened.append(u), True)[1]
try:
    for good in ("https://example.com/a", "http://example.com", "  https://x.test/  "):
        g = GuardApp()
        n0 = len(opened)
        r = app.DeskpilotApp._open_url(g, good)
        check("accepts %r" % good, r is True and len(opened) == n0 + 1 and not g.errors,
              (r, opened[n0:], g.errors))
    before = len(opened)
    for bad in ("javascript:alert(1)", "file:///C:/Windows/system32/calc.exe",
                "data:text/html,<script>alert(1)</script>", "", "   ", None,
                "https://a.test x", "https://a.test\nfile:///c:/x"):
        g = GuardApp()
        r = app.DeskpilotApp._open_url(g, bad)
        check("refuses %r" % (bad,), r is False and g.errors and len(opened) == before,
              (r, g.errors))
    g = GuardApp()
    app.DeskpilotApp._open_url(g, "https://ok.test/")
    check("opening sets the status bar", any("Opened" in s for s in g.status), g.status)
finally:
    webbrowser.open = real_open

print("\n=== 5. both shells share the one guard ===")
src = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
i = src.find("def _open_link_at")
tk_body = src[i:i + 700]
check("Tk's click handler calls _open_url (not webbrowser directly)",
      "self._open_url(url)" in tk_body, tk_body[:400])
# NOT "webbrowser.open appears once in the file": _open_image_file legitimately opens a
# local file URI too. The invariant is that the LINK path has one opener and it is guarded.
_opener = src[src.find("def _open_url"):src.find("def _open_url") + 1200]
check("_open_url is the only opener on the link path",
      _opener.count("webbrowser.open") == 1 and "webbrowser.open" not in tk_body,
      (_opener.count("webbrowser.open"), "webbrowser.open" in tk_body))
check("and the guard is a module constant, not restated per call site",
      bool(re.search(r"^OPENABLE_URL_RE = re\.compile", src, re.M))
      and src.count("OPENABLE_URL_RE = re.compile") == 1,
      src.count("OPENABLE_URL_RE"))
main = (HERE / "web_main.py").read_text(encoding="utf-8", errors="replace")
j = main.find("def open_url")
check("the web bridge marshals to the UI thread and calls _open_url",
      j >= 0 and "_open_url" in main[j:j + 700] and "_call" in main[j:j + 700],
      main[j:j + 300] if j >= 0 else "open_url MISSING")

print("\n=== 6. the page: delegated handler, correct selector ===")
ui = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")
k = ui.find('tr.addEventListener("click"')
blk = ui[k:k + 900] if k >= 0 else ""
check("a click listener is attached to the transcript container", k >= 0)
check("it selects a[data-link], not [data-link] (images use data-link too)",
      'closest("a[data-link]")' in blk, blk[:300])
check("it ALWAYS preventDefaults before deciding",
      blk.find("e.preventDefault()") < blk.find("https?:\\/\\/"), blk[:400])
check("it forwards to open_url", 'call("open_url"' in blk, blk[:400])
check("the listener is outside decorate() (cannot miss a later paint)",
      ui.find("function decorate") > k, (ui.find("function decorate"), k))

print("\n=== 7. the bubble width is a percentage, not a font-relative cap ===")
i = ui.find(".transcript .turn.user{")
rule = ui[i:ui.find("}", i)]
check("the user bubble still has a max-width (it needs one to right-align)",
      "max-width" in rule, rule[:200])
check("and it is a percentage, not a ch measure", "ch" not in rule, rule[:200])
# The VALUE is the owner's preference and has moved twice (min(78%,64ch) -> 92% -> 67%), so the
# source is pinned on its FORM and the browser half pins the painted result against whatever the
# source says. Asserting a literal here would fail on the next nudge without proving anything broke.
BUBBLE_PCT = float(re.search(r"max-width:\s*([\d.]+)%", rule).group(1)) / 100.0

print("\n=== 8. browser half: the click actually reaches the bridge ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the click path is UNVERIFIED. ***")
    print("CHAT LINKS OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1)

html_a, _, _ = render_text("Look at " + URL)
html_b, _, _ = render_text("bad javascript:alert(1) here")
BODY = html_a + html_b
doc = B.shell_doc(chrome={"chats": [{"id": "a1", "title": "T", "msgs": 2, "project": "",
                                    "running": False, "selected": True}],
                         "current": "a1", "busy": False, "html": BODY,
                         "project": None, "model": "m", "server": "s", "version": "t",
                         "ctx_pct": 10, "ctx_used": 100, "ctx_window": 1000, "ctx_text": "",
                         "msgs": 2, "status": "", "speed": "", "tps": "", "ttft": "",
                         "thinking": "Default", "temperature": "0.7", "studio": "off",
                         "prompt_on": True, "tools": [], "tools_off": False,
                         "attachments": [], "mcp": [], "search_hits": [], "search_note": "",
                         "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
                         "sidebar_collapsed": False, "panel_open": False},
                 transcript=BODY)
r = B.run_html(doc, r"""
  const out = {};
  const tr = document.getElementById("transcript");
  const a = tr.querySelector('a[data-link]');
  out.anchorFound = !!a;
  out.href = a ? a.getAttribute("href") : null;
  const before = window.__calls.length;
  const urlBefore = location.href;
  if (a) a.click();
  const calls = window.__calls.slice(before);
  out.openUrlCalls = calls.filter(c => c[0] === "open_url").map(c => c[1][0]);
  out.didNavigate = location.href !== urlBefore;

  /* An <img data-link> must NOT be stolen by the link handler - the zoom test owns it. */
  const img = document.createElement("img");
  img.setAttribute("data-link", "1");
  img.src = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
  tr.appendChild(img);
  const n2 = window.__calls.length;
  img.click();
  out.imgTriggeredOpenUrl = window.__calls.slice(n2).some(c => c[0] === "open_url");

  /* A hand-made unsafe anchor (renderer would never emit it) still must not navigate. */
  const bad = document.createElement("a");
  bad.setAttribute("href", "javascript:window.__pwned=1");
  bad.setAttribute("data-link", "1");
  bad.textContent = "bad";
  tr.appendChild(bad);
  const n3 = window.__calls.length;
  const u3 = location.href;
  bad.click();
  out.badCalledBridge = window.__calls.slice(n3).some(c => c[0] === "open_url");
  out.badNavigated = location.href !== u3;
  out.pwned = !!window.__pwned;

  /* Width: the bubble must be able to use the pane, not a 64ch column. Measured against the
     CONTENT box - clientWidth includes the pane's padding, and max-width is a percentage of the
     containing block's content width, so comparing the two directly is off by the padding. */
  const turn = tr.querySelector(".turn.user");
  const cs = getComputedStyle(tr);
  const padL = parseFloat(cs.paddingLeft) || 0;
  const padR = parseFloat(cs.paddingRight) || 0;
  out.maxWidth = turn ? getComputedStyle(turn).maxWidth : null;
  out.paneW = tr.clientWidth;
  out.paneContentW = tr.clientWidth - padL - padR;
  out.turnW = turn ? Math.round(turn.getBoundingClientRect().width) : null;
  return out;
""")
print("   browser says:", {k2: r.get(k2) for k2 in
                           ("anchorFound", "href", "openUrlCalls", "didNavigate",
                            "imgTriggeredOpenUrl", "badCalledBridge", "badNavigated",
                            "pwned", "maxWidth", "paneW", "paneContentW", "turnW")})
errs = r.get("__errors") or []
check("no JS errors on the page", not errs, errs[:3])
check("the anchor is present and clickable", r.get("anchorFound") is True)
check("clicking it calls open_url with the exact URL",
      r.get("openUrlCalls") == [URL], r.get("openUrlCalls"))
check("clicking it does NOT navigate the webview away", r.get("didNavigate") is False)
check("an <img data-link> is left alone", r.get("imgTriggeredOpenUrl") is False)
check("an unsafe anchor never reaches the bridge", r.get("badCalledBridge") is False)
check("and an unsafe anchor never navigates", r.get("badNavigated") is False)
check("nothing executed", r.get("pwned") is False)
mw = r.get("maxWidth") or "0"
pw = r.get("paneW") or 0
tw = r.get("turnW") or 0
# Chromium reports a percentage max-width back as e.g. "67%" rather than resolving it to px, so
# assert the specified form AND the painted result: the ratio is what the owner actually sees.
check("the bubble's max-width is a percentage, not a ch measure",
      mw.endswith("%") and abs(float(mw[:-1]) - BUBBLE_PCT * 100) < 0.5, (mw, BUBBLE_PCT))
pcw = r.get("paneContentW") or 0
check("and the painted bubble fills exactly that percentage of the pane's content box",
      pcw and tw and abs(tw / pcw - BUBBLE_PCT) < 0.02, (tw, pcw, (tw / pcw) if pcw else 0))
# The old cap was min(78%, 64ch) and MEASURED 430px in this exact viewport (64ch at the 13px chat
# font was the binding term). That is the number the change had to beat, so the floor is stated
# against it rather than against the current percentage - which is the owner's preference and moves.
# Absolute, not a ratio, so a change that shrinks the PANE cannot satisfy the check above and still
# leave a bubble no wider than the one being complained about.
check("the bubble is wider than the old 64ch column ever allowed (measured 430px here)",
      tw and tw > 500, (tw, pcw))

print("\nCHAT LINKS %s  %d passed, %d failed" % ("OK" if fail == 0 else "FAIL", ok, fail))
sys.exit(1 if fail else 0)
