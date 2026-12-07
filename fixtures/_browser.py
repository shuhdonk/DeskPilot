# -*- coding: utf-8 -*-
r"""Headless browser driver for the web shell's visual tests. NO new dependency.

Why this exists: `_gate.py` runs every `test_*.py` and **zero** of the 15 `_verify_*.py` visual
proofs. Those only ran when a human remembered them, which is exactly how the 2026-11-09
sidebar-clobber bug sat behind a green gate all evening - the one proof that would have caught it
was the one thing nothing invoked. A check nobody runs is documentation, not a test.

`playwright` is absent from npm and pip and `npx` refuses to fetch it, but the Playwright MCP
install already left a Chromium on disk. Driving it with flags is enough: the PAGE runs the
assertions, writes `RESULTS{json}END` into the DOM, and we read it back from `--dump-dom`.

Measured on this box (2026-11-10): JS executes, `getBoundingClientRect()` returns real layout,
`getComputedStyle()` and custom properties read correctly, `elementFromPoint()` hit-testing works,
synthetic `PointerEvent` dispatch fires handlers, and a launch costs ~0.38 s.

⚠ `--window-size=1200,900` yields `innerWidth x innerHeight = 1184 x 692`. Read the viewport from
the page; never assume the flag value.
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import pathlib

HERE = pathlib.Path(__file__).resolve().parent

# Chrome flags. --virtual-time-budget lets the page's own timers/RAF settle before the dump, so a
# 20 Hz pump does not have to be waited on in real time.
FLAGS = ["--headless=new", "--disable-gpu", "--no-sandbox",
         "--allow-file-access-from-files", "--hide-scrollbars",
         "--virtual-time-budget=3000"]


def chrome_exe():
    """Locate the Chromium the Playwright MCP install already put on disk."""
    base = pathlib.Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "ms-playwright"
    for cand in sorted(base.glob("chromium-*/chrome-win64/chrome.exe")):
        if cand.exists():
            return cand
    return None


def browser_available():
    return chrome_exe() is not None


# Installed into <head> BEFORE the page's own scripts, so a load-time crash is recorded rather
# than silently producing an empty result. A gate that cannot see a JS error can pass a broken UI.
_ERR_HOOK = (
    "<script>window.__dpErrors=[];"
    "window.onerror=function(m,s,l,c){window.__dpErrors.push(String(m)+' @'+l+':'+c);};\n"
    "window.addEventListener('unhandledrejection',function(e){"
    "window.__dpErrors.push('unhandledrejection: '+String(e&&e.reason));});</script>")

_WRITER = (
    "<div id=\"__dpout\"></div><script>\n"
    "(function(){\n"
    "  var R;\n"
    "  try { R = (function(){%s})(); } catch (e) { R = {THROW: String(e && e.stack || e)}; }\n"
    "  if (R && typeof R.then === 'function') {\n"
    "    R.then(function(v){ v.__dpErrors = window.__dpErrors;"
    " document.getElementById('__dpout').textContent ="
    " 'RESULTS' + JSON.stringify(v) + 'END'; })\n"
    "      .catch(function(e){ document.getElementById('__dpout').textContent ="
    " 'RESULTS' + JSON.stringify({THROW:String(e), __dpErrors:window.__dpErrors}) + 'END'; });\n"
    "  } else {\n"
    "    R.__dpErrors = window.__dpErrors;\n"
    "    document.getElementById('__dpout').textContent ="
    " 'RESULTS' + JSON.stringify(R) + 'END';\n"
    "  }\n"
    "})();\n"
    "</script>")


def run_html(html, assert_js, timeout=120, window="1200,900"):
    """Render `html` headless and evaluate `assert_js` inside it.

    `assert_js` is a **function body** that returns an object (sync, or a Promise - both handled).
    Returns that object with `__dpErrors` (page-level JS errors) attached.

    Raises RuntimeError when the browser is missing or produced no result, so a test cannot read a
    failure-to-launch as a pass.
    """
    exe = chrome_exe()
    if exe is None:
        raise RuntimeError(
            "no ms-playwright chromium under %%LOCALAPPDATA%%\\ms-playwright\\chromium-*\\ "
            "- install the Playwright MCP browser or skip the browser tests")
    # Both injections are positioned by STRUCTURE, never by replacing the first match of a tag
    # string. The first version used html.replace("</body>", WRITER, 1), and a page that builds an
    # HTML document in a JavaScript string (the C8 artifact viewer does) contains that sequence
    # earlier than the real tag - so the writer was pasted inside a string literal, the page script
    # died, and every browser check failed with "the page never wrote a result" while the page itself
    # was fine. Anchoring on structure cannot be reached by page content at all:
    #   * the FIRST "<head>" open tag is always the real one - scripts come after it;
    #   * the LAST "</body>" is where a writer belongs, after every script.
    k = html.find("<head>")
    if k >= 0:
        k += len("<head>")
        html = html[:k] + _ERR_HOOK + html[k:]
    else:
        html = "<head>" + _ERR_HOOK + "</head>" + html
    writer = _WRITER % assert_js
    m = html.rfind("</body>")
    if m >= 0:
        m += len("</body>")
        html = html[:m] + writer + html[m:]
    else:
        html += writer

    # One temp dir per rendered page, removed by the finally at the end of this function.
    # It used to be left behind: 18,793 dpbr_* directories and 61 GB in %TEMP% from gate
    # runs on a drive with 30 GB free, and this programme has already had two disk-fill
    # failures that surfaced as unrelated "broken control" failures. The try opens HERE,
    # around everything that can raise, because the raise-paths are exactly the ones a
    # suite hits while a check is being written - when the volume is highest.

    try:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dpbr_"))
        doc = tmp / "page.html"
        doc.write_text(html, encoding="utf-8")
        cmd = [str(exe)] + FLAGS + ["--user-data-dir=" + str(tmp / "ud"),
                                    "--window-size=" + window,
                                    "--dump-dom", doc.as_uri()]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        out = (r.stdout or "") + "\n" + (r.stderr or "")
        # Locate the result by its CONTAINER, not by scanning for a sentinel. Two traps:
        #  * the writer script's own source contains the literals 'RESULTS' and 'END', so
        #    rfind('END') lands inside the page source and swallows the JSON (this bit me first);
        #  * a bare find('RESULTS') can land on that script text too. The div is emitted BEFORE the
        #    script and its textContent is set to the payload, so the dump reads
        #    `<div id="__dpout">RESULTS{...}END</div><script>` - anchor on the div's opening tag and
        #    decode the first JSON value after it.
        anchor = out.find('id="__dpout"')
        if anchor < 0:
            raise RuntimeError("browser dumped no result div (rc=%d). Output tail: %s"
                               % (r.returncode, out[-600:].replace("\n", " ")))
        # The div's textContent is exactly RESULTS{json}END, so anchor on the marker+brace pair.
        # (Not find('{') alone: with an empty div that walks into the writer script and reports a JS
        # syntax error as "unparseable JSON". Not a </div> bound either: JSON.stringify does not
        # escape '<', so a payload containing that literal would truncate the JSON.)
        marker = out.find("RESULTS{", anchor)
        if marker < 0:
            raise RuntimeError("result div holds no payload - the page never wrote a result (rc=%d). "
                               "Tail: %s" % (r.returncode, out[anchor:anchor + 300]))
        brace = marker + len("RESULTS")
        # The payload lives in a TEXT NODE, so --dump-dom serialised it as HTML: every `<`, `>` and `&`
        # inside a returned string arrived entity-encoded, and raw_decode happily parsed the corrupted
        # text. A test asserting `"<b>" in text` would fail on a page that escaped correctly - and the
        # inverse (asserting the entity form) would pass on a page that escaped twice. Decode the four
        # escapes a text-node serialiser performs.
        # The HTML spec's "escape a data block" is a SINGLE pass over & / U+00A0 / < / >, so every &
        # that starts an entity in the output is a fresh one: undo <, > and nbsp first, & LAST. Doing
        # & first would turn a literal "&lt;" in the payload into "<" and then re-unescape it.
        # NOT html.unescape: that also maps &quot; and friends, which a text node never emits, and it
        # would inject a bare quote into the JSON stream.
        tail = out[brace:]
        for _ent, _ch in (("&lt;", "<"), ("&gt;", ">"), ("&nbsp;", "\u00a0"), ("&amp;", "&")):
            tail = tail.replace(_ent, _ch)
        try:
            obj, _end = json.JSONDecoder().raw_decode(tail, 0)
        except Exception as e:
            raise RuntimeError("unparseable browser result (%s): %r"
                               % (e, out[brace:brace + 400]))
        if isinstance(obj, dict) and obj.get("THROW"):
            raise RuntimeError("assertion script threw: %s" % str(obj["THROW"])[:500])
        return obj
    finally:
        # ignore_errors on purpose: Chromium is handed --user-data-dir INSIDE this directory,
        # so on Windows its files can still be held briefly after the process exits. A cleanup
        # that raised would turn a passing render into a suite failure, which is worse than the
        # leak it fixes.
        shutil.rmtree(tmp, ignore_errors=True)


# ── the web shell, with a stubbed bridge ────────────────────────────────────────────────────
_CHROME_DEFAULTS = {
    "chats": [{"id": "c1", "title": "Alpha", "msgs": 4, "project": ""},
              {"id": "c2", "title": "Beta", "msgs": 2, "project": "proj"}],
    "current": "c1", "id": "c1", "title": "Alpha", "project": "", "msgs": 4,
    "sidebar": True, "sidebar_width": 300, "composer_height": 0,
    "tools": [], "tools_off": False, "attachments": [], "search_hits": [],
    "search_q": "", "search_note": "", "ui_font_size": 13, "chat_font_size": 13,
    "ctx_used": 1000, "ctx_window": 10000, "ctx_pct": 10.0, "ctx_source": "test",
    "ctx_text": "1k / 10k", "temperature": "0.7", "thinking": "Default", "studio": "off",
    "model": "test-model", "server": "http://test/v1", "version": "test",
    "busy": False, "status": "", "send_text": "Send", "mic_on": False, "tts_on": False,
    "prompt_on": True, "perm": "ask", "mcp": [], "speed": "123 tok/s  ttft 0.4s",
}

_STUB = """
window.__calls = [];
(function () {
  const BOOT = {chrome: __C__, css: __CSS__, html: __H__, pending_toasts: []};
  window.pywebview = {api: new Proxy({}, {get: (_t, k) => (...a) => {
    window.__calls.push([String(k), a]);
    if (k === 'boot') return Promise.resolve(JSON.parse(JSON.stringify(BOOT)));
    if (k === 'state') return Promise.resolve(JSON.parse(JSON.stringify(BOOT.chrome)));
    /* A test can stage a reply for any method by setting window.__dpResponses = {name: value}
       before triggering the call. Without this the stub answers {} and a test that needs a real
       payload (a diff, a subagent list) can only assert the call happened, not what the page did
       with the answer. */
    if (window.__dpResponses && (k in window.__dpResponses))
      return Promise.resolve(JSON.parse(JSON.stringify(window.__dpResponses[k])));
    return Promise.resolve({});
  }, has: () => true})};
})();
"""


def shell_doc(chrome=None, transcript="<p>hello</p>", css=None):
    """The real `web_ui.html` markup + CSS + JS, with a stub bridge serving `chrome`.

    Sliced out of the live file rather than duplicated, so a test can never drift from the shell it
    is supposed to be proving (a copy of the markup would keep passing after the real one broke).

    `css` is the renderer's generated stylesheet - the one the app ships in `boot()` and the page
    injects at startup. It used to be hardcoded "", which silently made every COLOUR assertion in
    every browser test vacuous: the Tk tag table's colours (headings, code, quotes, errors) live in
    that stylesheet, so a page built here renders them as inherited body text and a test could only
    ever measure the wrong thing. Pass the real one: `css=HtmlRenderer(buf.tag_map()).stylesheet()`.
    """
    H = (HERE / "web_ui.html").read_text(encoding="utf-8")
    body_open = re.search(r"<body[^>]*>", H)
    if not body_open:
        raise RuntimeError("web_ui.html has no <body> - the slice recipe no longer applies")
    script_at = H.index("<script>")
    head_inner = H[H.index("<head>") + len("<head>"):H.index("</head>")]
    body_markup = H[body_open.end():script_at].replace(
        '<div class="transcript-inner"></div>', "")
    script_body = H[script_at + len("<script>"):H.index("</script>", script_at)]
    merged = dict(_CHROME_DEFAULTS)
    merged.update(chrome or {})
    merged.setdefault("html", transcript)
    merged.setdefault("css", css or "")
    # __H__ is the transcript boot() actually paints. It used to be a hardcoded "<div></div>",
    # which made the `transcript` argument dead: boot() overwrote whatever the caller seeded, so a
    # test that rendered real markup into the pane silently tested an empty one. No caller passed
    # `transcript` before the C7 quote suite, so nothing depended on the old behaviour.
    boot_html = merged.get("html") or transcript
    # ONE pass with a callable, not two sequential .replace() calls: replacing __C__ first would
    # leave the injected transcript JSON in the string, where a later replace of __H__ could match
    # inside it. A function replacement also skips backslash processing, so no escaping is needed.
    vals = {"__C__": json.dumps(merged), "__H__": json.dumps(boot_html),
            "__CSS__": json.dumps(merged.get("css") or "")}
    stub = re.sub("|".join(re.escape(k) for k in vals),
                  lambda m: vals[m.group(0)], _STUB)
    return ("<!doctype html><html><head><meta charset='utf-8'><script>" + stub + "</script>"
            + head_inner + "</head>" + body_open.group(0) + body_markup
            + "<script>" + script_body + "</script></body></html>")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    print("chromium:", chrome_exe())
    r = run_html("<!doctype html><html><head></head><body><div id=x style='width:123px'></div>"
                 "</body></html>",
                 "return {w: document.getElementById('x').getBoundingClientRect().width};")
    print("selftest:", r)
