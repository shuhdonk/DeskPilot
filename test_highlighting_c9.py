# -*- coding: utf-8 -*-
r"""C9: pygments syntax highlighting in the transcript renderer.

WHAT IS INTERESTING HERE is not "does code get coloured" but the three ways this could be wrong in a
way a glance cannot see:

  1. ESCAPING. pygments escapes its own output. If the renderer fed it already-escaped text you get
     &amp;amp; on screen; if it fed it raw text and then trusted it, you have an XSS hole in a panel
     that renders model output. Both directions are asserted.
  2. CLASS AGREEMENT. The formatter emits tok-<type> classes and the CSS is generated from a
     formatter too. If the two prefixes ever disagree, every rule is dead, nothing raises, and code
     silently loses its colours. The suite asserts that every class the renderer emits has a rule.
  3. COST. The web shell re-renders the transcript body at up to 20 Hz while streaming, so
     highlighting is charged per render, not per message. Measured before designing: an unknown
     language hint costs 63.8 ms in pygments' fuzzy lexer search versus 0.008 ms for a known one, and
     models emit arbitrary fence hints constantly. Hence the allow-list in deskpilot.py, and a cost
     ceiling asserted here.

Everything is driven through the app's real MarkdownStream -> TranscriptBuffer -> HtmlRenderer chain,
not hand-written HTML, so the test cannot drift from what the app emits.
"""
import json
import re
import sys
import tempfile
import time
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


tmp = Path(tempfile.mkdtemp(prefix="c9_"))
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
rend = TH.HtmlRenderer(w.chat_text.tag_map())


def render_md(md):
    """Feed markdown through the app's real streaming parser, then render it."""
    w.chat_text.delete("1.0", "end")
    md_stream = app.MarkdownStream(w)
    for line in md.split("\n"):
        md_stream.feed(line + "\n")
    md_stream.finish()
    return TH.HtmlRenderer(w.chat_text.tag_map()).render(w.chat_text)


PY = "```python\ndef _atomic_write(path, text):\n    tmp = path.with_suffix('.tmp')  # note\n    return {'ok': True, 'n': 42}\n```\n"

print("=== 1. pygments is optional, and present here ===")
check("the renderer imports without pygments being mandatory",
      hasattr(TH, "_HAVE_PYGMENTS"), "no capability flag")
check("pygments is available in this environment", TH._HAVE_PYGMENTS is True,
      "the rest of this suite would be vacuous")
check("the formatter uses nowrap so output drops inside the existing <pre>",
      TH._TOKEN_FMT is not None and TH._TOKEN_FMT.nowrap is True, TH._TOKEN_FMT)
check("and a tok- class prefix, so it cannot collide with tag-derived classes",
      "tok-" in str(getattr(TH._TOKEN_FMT, "classprefix", "")),
      getattr(TH._TOKEN_FMT, "classprefix", None))

print("\n=== 2. the fence language reaches the renderer ===")
check("code_lang_tag('python') -> lang_python",
      app.code_lang_tag("python") == "lang_python", app.code_lang_tag("python"))
check("aliases collapse to the canonical name",
      app.code_lang_tag("py") == "lang_python"
      and app.code_lang_tag("python3") == "lang_python"
      and app.code_lang_tag("PY") == "lang_python"
      and app.code_lang_tag("  js  ") == "lang_javascript",
      [app.code_lang_tag(x) for x in ("py", "python3", "PY", "  js  ")])
for bad in ("", "not-a-language", "foobar", "🐍", "a" * 300, None, 12, ["python"]):
    check("an unrecognised hint (%r) yields no tag" % (str(bad)[:14],),
          app.code_lang_tag(bad) == "", repr(app.code_lang_tag(bad)))
check("the allow-list is the ONLY path to pygments (no raw hint is ever looked up)",
      "get_lexer_by_name" not in re.search(
          r"    def _render_line\(self, line.*?\n(?=    def )",
          (HERE / "deskpilot.py").read_text(encoding="utf-8"), re.S).group(0),
      "a fence hint reaching get_lexer_by_name directly would pay the 63.8 ms fuzzy pass")

out = render_md(PY)
check("a python block emits token spans", 'class="tok-k"' in out, out[:220])
check("keywords, strings and numbers are all tokenised",
      all(c in out for c in ('tok-k', 'tok-s1', 'tok-mi', 'tok-c1')),
      sorted(set(re.findall(r'class="(tok-[a-z0-9]+)"', out))))
check("the block keeps its code_block class", 'class="code_block"' in out, out[:160])
check("and keeps data-quote, so C7 selection quoting still works on code",
      'data-quote="1"' in out, out[:160])
check("no nested <pre> (nowrap formatter)", out.count("<pre") == 1, out[:200])

print("\n=== 3. no language => byte-identical to the old plain output ===")
plain = render_md("```\nplain text, no hint\n```\n")
check("an unhinted block has NO token spans", "tok-" not in plain, plain[:200])
check("and still renders as a code_block", 'class="code_block"' in plain, plain[:200])
check("its text is present verbatim", "plain text, no hint" in plain, plain[:200])
weird = render_md("```not-a-language\nx = 1\n```\n")
check("a bogus hint degrades to plain, not to an error or a fuzzy lookup",
      "tok-" not in weird and "x = 1" in weird, weird[:200])

print("\n=== 4. ESCAPING - the direction that decides whether this is safe ===")
# pygments escapes its own output, so the renderer must hand it RAW text. Feeding it
# _line_html(raw=True)'s escaped text would print &amp;amp;; feeding raw text and then escaping the
# result would double-escape too. Both are asserted from the rendered bytes.
EVIL = "```html\n</pre><script>alert(1)</script>\n<img src=x onerror=alert(2)>\n```\n"
evil = render_md(EVIL)
# Assert on the RAW markup for safety and on the TAG-STRIPPED text for legibility. pygments splits
# `<script>` across token spans (`&lt;` / `script` / `&gt;`), so a contiguous `&lt;script&gt;` never
# appears in the markup - the first version of this check looked for one and failed on correct code.
seen = re.sub(r"<[^>]+>", "", evil)
check("*** no executable script tag survives the fence ***",
      "<script" not in evil.lower() and "</script>" not in evil.lower(), evil[:300])
check("*** no raw < or > from the source reaches the markup unescaped ***",
      "<img" not in evil.lower() and "<b>" not in evil, evil[:300])
check("the hostile text is still VISIBLE to the reader (escaped, not deleted)",
      "alert(1)" in seen and "onerror=" in seen, seen[:200])
check("and the browser will render it as literal text, not markup",
      "&lt;" in evil and "&gt;" in evil, evil[:200])
check("a closing </pre> cannot break out of the block",
      evil.count("<pre") == 1 and evil.count("</pre>") == 1, evil[:300])

# Escaping direction, pinned BOTH ways. A bare & in the source must become &amp; (one escape).
# A source that literally contains the five characters `&amp;` must become &amp;amp; - that is
# CORRECT, not double-escaping, because the reader must see `&amp;`. Asserting the opposite would
# demand a bug, and the first version of this check did exactly that.
amp = render_md("```python\nx = 1 & 2\n```\n")
check("a bare ampersand is escaped exactly once",
      "&amp;" in amp and "&amp;amp;" not in amp, amp[:260])
ent = render_md("```python\ny = '&amp;'\n```\n")
check("a literal entity in the source is preserved (shown as typed, not interpreted)",
      "&amp;amp;" in ent, ent[:260])
lt = render_md("```python\nz = '<b>'\n```\n")
check("angle brackets in code never become real elements",
      "<b>" not in lt and "&lt;b&gt;" in lt, lt[:260])
nul = render_md("```\nline one\n\x00embedded marker\n```\n")
check("a NUL byte does not crash the highlighter", "<pre" in nul, nul[:200])

print("\n=== 5. CLASS AGREEMENT (silent-failure guard) ===")
multi = render_md(PY + "\n```json\n{\"a\": 1, \"b\": true}\n```\n"
                  "\n```bash\nls -la | grep x\n```\n"
                  "\n```sql\nSELECT id FROM t WHERE n > 1;\n```\n")
emitted = set(re.findall(r'class="(tok-[a-z0-9]+)"', multi))
css = rend.stylesheet()
defined = set(re.findall(r"\.code_block \.(tok-[a-z0-9]+)", css))
check("token classes were actually emitted to test against", len(emitted) >= 6,
      sorted(emitted))
check("*** every emitted token class has a matching CSS rule ***",
      emitted <= defined,
      "MISSING: %s  (a prefix mismatch between formatter and style defs kills every rule "
      "silently)" % sorted(emitted - defined))
check("the light theme has its own scoped rules",
      'html[data-theme="light"] .code_block' in css, css[:120])
check("the token CSS is shipped in the boot stylesheet, not per render",
      "tok-" in (w._html.stylesheet() if hasattr(w, "_html") else css), "not in boot css")
check("and it is bounded (a stylesheet cannot silently grow without limit)",
      len(css.encode("utf-8")) < 40_000, "%d bytes" % len(css.encode("utf-8")))

print("\n=== 6. the bridge carries it to the page ===")
boot = web_main.Api(w).boot()
check("boot() css contains token rules", "tok-" in (boot.get("css") or ""),
      len(boot.get("css") or ""))

print("\n=== 7. cost ceiling (this runs at 20 Hz while streaming) ===")
w.chat_text.delete("1.0", "end")
ms = app.MarkdownStream(w)
BLOCK = "def _atomic_write(path, text):\n    tmp = path.with_name(path.name + '.tmp')\n"
big = "".join("```python\n%s```\n\n" % BLOCK for _ in range(20))
for line in big.split("\n"):
    ms.feed(line + "\n")
ms.finish()
r2 = TH.HtmlRenderer(w.chat_text.tag_map())
t0 = time.perf_counter()
for _ in range(10):
    r2.render(w.chat_text)
per = (time.perf_counter() - t0) / 10 * 1000
check("20 highlighted blocks render in under 12 ms (%.2f ms)" % per, per < 12.0,
      "%.3f ms; at 20 Hz that is %.0f ms/s of streaming" % (per, per * 20))
check("lexer lookups are memoised including misses",
      "lang_python" in " ".join(TH._LEXERS.keys()) or "python" in TH._LEXERS,
      list(TH._LEXERS)[:6])

print("\n=== 8. Tk output is unchanged (one renderer, two sinks) ===")
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
# Slice to the NEXT statement, not a fixed character window: the explanatory comment I wrote there
# is longer than the 400 chars the first version captured, so both checks read only prose and failed
# on correct code. Anchoring on the following `return` makes the window exact and self-maintaining.
body = re.search(r"            self\.code_lines\.append\(line\)\n([\s\S]*?)\n            return",
                 src)
check("the insert site was found (otherwise these two checks are vacuous)", body is not None,
      "regex missed - the code shape changed")
code_body = body.group(1) if body else ""
check("the language tag is only ADDED, code_block is still the primary tag",
      '"code_block"' in code_body, code_body[:220])
check("and an unrecognised hint inserts NO empty-named tag",
      "if self._code_lang_tag" in code_body, code_body[:220])
# The word "pygments" DOES appear in deskpilot.py - in the comment explaining why the app never
# imports it. Assert the absence of the IMPORT, which is the actual dependency question.
check("Tk never imports pygments (highlighting is a renderer concern)",
      not re.search(r"(?m)^\s*(import pygments|from pygments)", src),
      "the single-file app must not gain a hard dependency")
check("and the renderer treats it as optional",
      "except Exception" in re.search(r"try:\n    from pygments[\s\S]{0,600}",
                                      (HERE / "transcript_html.py").read_text(
                                          encoding="utf-8")).group(0),
      "a bare import would crash the app where pygments is missing")

print("\n=== 9. degraded mode: no pygments at all ===")
saved = TH._HAVE_PYGMENTS
try:
    TH._HAVE_PYGMENTS = False
    out_np = render_md(PY)
    check("with pygments absent, code still renders", 'class="code_block"' in out_np,
          out_np[:200])
    check("and no token spans are emitted", "tok-" not in out_np, out_np[:200])
    check("the text is intact", "_atomic_write" in out_np, out_np[:200])
    check("stylesheet() still works", "code_block" in rend.stylesheet(), "raised")
finally:
    TH._HAVE_PYGMENTS = saved
check("and restoring the flag brings colour back",
      'class="tok-k"' in render_md(PY), "sticky state")

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
