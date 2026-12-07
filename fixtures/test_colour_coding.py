# -*- coding: utf-8 -*-
"""Colour coding: the chat box and the inspector tabs must say WHAT a thing is, by hue.

The owner's rule (2026-11-10): "shell is in orange, tool call is in blue, red when there is an error
etc", "thought is like a gray lighter type color", and the same discipline in the right-hand panel's
tabs.

Three traps this suite is built around, all learned writing it:

1. MEASURE THE LEAF, BUT NOT ANY LEAF. The renderer puts an accordion's colour on the inner span and
   leaves the clickable wrapper inheriting, so reading the wrapper reports body-grey for a header that
   renders coloured. But a code block contains a COPY BUTTON whose own colour is --dim, so "deepest
   text node" walks into the chrome and reports the button instead of the code. The helper below takes
   the colour of the element itself and only descends when the element carries no colour of its own.

2. A COLOUR ASSERTION IS VACUOUS UNLESS THE GENERATED STYLESHEET IS IN THE PAGE. The Tk tag table's
   colours live in `HtmlRenderer.stylesheet()`, which the app ships in `boot().css`.
   `_browser.shell_doc` used to hardcode `css: ""`, so every browser test rendered those elements as
   inherited body text and could only measure the wrong thing. The harness now takes `css=`; the first
   check proves the stylesheet arrived, before any hue is trusted.

3. ASSERT HUE FAMILIES, NOT HEXES. The desktop palette (COL: accent #3B82F6, warning #F59E0B) and the
   web palette (--accent #4C8DFF, --warning #D29922) are deliberately different, and the page overrides
   some tag-table colours with its own tokens. Asserting one exact hex across both views either fails
   on correct code or forces a palette change nobody asked for. What the owner asked for is that a
   shell run READS orange and a tool call READS blue - so that is what is asserted, via hue+saturation
   classification. Exact values are asserted only where the tag table is the sole source (inline code,
   headings, code blocks).
"""
import io, sys, pathlib, tempfile, colorsys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

tmp = pathlib.Path(tempfile.mkdtemp(prefix="colour_"))
import deskpilot as app
app.SETTINGS_FILE = tmp / "s.json"
app.CHATS_FILE = tmp / "c.json"
app.GEN_DIR = tmp / "g"
app.PROMPT_FILE = tmp / "p.md"
import _browser as B
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

PASS = FAIL = 0


def check(name, got, want, why=""):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print("PASS %s" % name)
    else:
        FAIL += 1
        print("FAIL %s\n       got  %r\n       want %r\n       %s" % (name, got, want, why))


def truthy(name, cond, why=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS %s" % name)
    else:
        FAIL += 1
        print("FAIL %s\n       %s" % (name, why))


def rgb_of(s):
    """'rgb(125, 211, 252)' / '#7DD3FC' -> (125,211,252). The page returns the functional form and
    the tag table stores hex, so a comparison that handles only one of them fails on correct code."""
    if not s or s == "MISSING":
        return None
    s = str(s).strip()
    if s.startswith("rgb"):
        parts = s[s.index("(") + 1:s.rindex(")")].split(",")[:3]
        try:
            return tuple(int(round(float(p))) for p in parts)
        except ValueError:
            return None
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 6:
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return None


def hue_family(s):
    """orange / blue / green / red / grey / light / dark - the thing the owner is actually naming."""
    c = rgb_of(s)
    if c is None:
        return "MISSING"
    r, g, b = [v / 255.0 for v in c]
    h, sat, val = colorsys.rgb_to_hsv(r, g, b)
    deg = h * 360.0
    if sat < 0.18:                       # too little chroma to name a hue
        return "light" if val > 0.80 else ("grey" if val > 0.45 else "dark")
    if deg < 22 or deg >= 342:
        return "red"
    if deg < 48:
        return "orange"
    if deg < 70:
        return "yellow"
    if deg < 165:
        return "green"
    if deg < 200:
        return "cyan"
    if deg < 265:
        return "blue"
    return "purple"


# ── the transcript, built through the APP'S OWN render methods ───────────────────────────────
a = app.DeskpilotApp.__new__(app.DeskpilotApp)
buf = TranscriptBuffer()
a.chat_text = buf
a.settings = {"tool_permissions": {}, "chat_font_size": 13}
a._code_buttons = []
a._link_marks = []
a._accordions = {}
a._pending_tool_output = None
a._reasoning_sid = None
a._reasoning_sids = []
a._viewing_run_chat = lambda: True
a._autoscroll = lambda *x, **k: None
a._configure_text_tags()

# ⚠ THE RENDERER IS BUILT HERE, BEFORE ANY DRAWER EXISTS - mirroring web_main._init_ui, which does
# `self._configure_text_tags()` then `self._html = HtmlRenderer(self.chat_text.tag_map())` at startup.
# Building it after the accordions are minted (which every earlier probe, including the first draft of
# this file, did) hides the bug this suite exists to catch: the renderer's tag -> CSS table is a
# snapshot, so tags minted later were invisible to it and every header rendered uncoloured. The app
# showed white tool-call headers while this suite reported 32 passes.
R = HtmlRenderer(buf.tag_map())

buf.insert("end", "You\n", ["user_hdr"])
buf.insert("end", "The hub drops events when two tabs are open.\n\n", ["body"])


class _Sink:
    def __init__(s, b):
        s.chat_text = b
        s.settings = {"chat_font_size": 13}
        s._code_buttons = []
        s._link_marks = []

    def _add_code_button(s, *x, **k):
        return None

    def _register_link(s, *x, **k):
        return None


st = app.MarkdownStream(_Sink(buf))
st.body_tag = "asst_body"
st.feed("Reading the hub.\n\n## Fix\n\nKeep a `set` per session.\n\n```python\nsubs = {}\n```\n\n"
        "> quoted line\n")
st.finish()
a._ui_tool_call_accordion("run_shell", {"command": "go test -race ./..."})
a._ui_tool_output_start("run_shell")
a._ui_tool_output_accordion("run_shell", "ok  pkg/agent  1.412s")
a._ui_tool_call_accordion("read_local_file", {"path": "hub.go"})
a._ui_tool_output_start("read_local_file")
a._ui_tool_output_accordion("read_local_file", "ERROR: path is outside the workspace")
sid = a._ensure_reasoning_section()
buf.insert("end", "Reading the hub first, then the registry.\n", [sid + "_body"])
# The error and note lines belong in the fixture: an earlier version asserted .error against a
# transcript that never contained one, and the check reported MISSING as if the app were broken.
buf.insert("end", "boom: server refused the request\n", ["error"])
buf.insert("end", "note: context compacted\n", ["note"])

TRANSCRIPT = R.render(buf)
# Read the RENDERER that produced the HTML above, and read its FROZEN boot snapshot - not the buffer,
# and not _styles, which render() legitimately refreshes. Asserting a reported value instead of this
# is how the first version of this guard stayed green on broken code (control c60 caught it): the
# check has to be about the object that did the work, evaluated where the work happened.
RENDERER_SAW_DRAWERS_AT_BOOT = any(k.startswith("acc_") for k in R._boot_styles)
CSS = R.stylesheet()

FILES = [{"turn_id": "t1", "path": "C:/x/hub.go", "name": "hub.go", "dir": "C:/x",
          "state": "modified", "now_bytes": 20480, "turn_ts": "2026-11-10T15:01:22"},
         {"turn_id": "t1", "path": "C:/x/new.py", "name": "new.py", "dir": "C:/x",
          "state": "new", "now_bytes": 512, "turn_ts": "2026-11-10T15:02:10"},
         {"turn_id": "t2", "path": "C:/x/old.py", "name": "old.py", "dir": "C:/x",
          "state": "deleted", "now_bytes": None, "turn_ts": "2026-11-10T15:03:44"}]
# The Shell rows come from the APP's own _panel_shell(), not hand-written dicts. A first version
# hardcoded them, which made the whole `kind` plumbing untested: breaking the backend's classification
# left the test green because the test had asserted the colour of data it invented itself (control c57
# is exactly that break, and it only went red once the rows came from the real function).
SHELL_MSGS = [
    {"role": "user", "content": "run the tests"},
    {"role": "assistant", "content": "",
     "tool_calls": [{"id": "c1", "function": {"name": "run_shell",
                                              "arguments": '{"command": "go test -race ./..."}'}}]},
    {"role": "tool", "tool_call_id": "c1", "name": "run_shell",
     "content": "ok  pkg/agent  1.412s", "dur": 27.0},
    {"role": "assistant", "content": "",
     "tool_calls": [{"id": "c2", "function": {"name": "read_local_file",
                                              "arguments": '{"path": "hub.go"}'}}]},
    {"role": "tool", "tool_call_id": "c2", "name": "read_local_file",
     "content": "ERROR: path is outside the workspace", "dur": 0.2},
]
SHELL = a._panel_shell({"messages": SHELL_MSGS})
SEGS = {"total": 42200, "system": 154, "tools": 6100, "mcp": 1010, "messages": 33500,
        "tools_count": 22, "mcp_count": 1}

CHROME = {"html": TRANSCRIPT, "chats": [{"id": "a1", "title": "T", "msgs": 8, "project": "",
                                         "running": False, "selected": True}],
          "current": "a1", "busy": False, "ui_font_size": 13, "chat_font_size": 13,
          "panel_open": True, "panel_width": 430, "panel_tab": "files",
          "panel_files": FILES, "panel_revertable": 2, "panel_shell": SHELL,
          "ctx_segments": SEGS, "ctx_compact_pct": 80, "ctx_pct": 32, "ctx_used": 42200,
          "ctx_window": 131000, "ctx_text": "42.2k / 131k", "tools": [], "attachments": [],
          "mcp": [], "search_hits": [], "model": "m", "server": "s", "version": "t",
          "thinking": "Default", "temperature": "0.7", "studio": "off", "prompt_on": True,
          "status": "", "speed": "", "msgs": 8, "title": "T", "project": None, "diff": None}

PROBE = """
  const cs = el => getComputedStyle(el).color;
  const root = getComputedStyle(document.documentElement);
  const T = {};
  for (const k of ['--text','--dim','--faint','--accent','--success','--danger','--warning'])
    T[k] = root.getPropertyValue(k).trim();
  const o = {tokens: T};

  o.cssPresent = Array.from(document.styleSheets).some(ss => {
    try { return Array.from(ss.cssRules).some(r => r.selectorText === '.inline_code'); }
    catch (e) { return false; }
  });

  /* The colour of the text you actually READ: the colour of the element holding the LONGEST text node
     in the subtree. Two wrong shortcuts this replaces, both hit while writing these checks:
       - the element's own computed colour. getComputedStyle never returns 'inherit', so an accordion
         wrapper reports the body colour it inherits while the real hue sits on the inner span.
       - the deepest / first text node. A code block's copy button is deeper than nothing and is
         coloured --dim, and a header's "▶ " marker is a 2-char text node sitting directly in the
         wrapper - either one reports chrome as content. The longest run of text is the content. */
  const own = el => {
    let best = null, len = -1;
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const t = (n.nodeValue || '').trim();
      if (t.length > len) { len = t.length; best = n.parentElement; }
    }
    return best ? cs(best) : cs(el);
  };
  const col = sel => { const el = document.querySelector(sel);
                       return el ? own(el) : 'MISSING'; };

  o.chat = {
    user_hdr: col('.transcript .user_hdr'),
    asst_body: col('.transcript .asst_body'),
    h2: col('.transcript h2'),
    // C9 changed what this has to measure. own() descends to the longest text node because an
    // accordion wrapper reports the body colour it INHERITS while the real hue sits on an inner span.
  // But a highlighted code block's inner spans are TOKENS - descending now returns a keyword's
  // colour, not the block's. The block's own computed colour is the thing this check is about: it
  // comes from the tag table, which is the invariant shared with Tk. getComputedStyle never returns
  // 'inherit', and .code_block{color:#D1D5DB} applies to this element directly, so reading it here
  // is exact rather than a workaround.
  code_block: (() => { const el = document.querySelector('.transcript pre.code_block');
                       return el ? cs(el) : 'MISSING'; })(),
    quote: col('.transcript blockquote'),
    error: col('.transcript .error'),
    note: col('.transcript .note'),
    inline_code: col('.transcript code.inline_code'),
    inline_code_class: (() => { const el = document.querySelector('.transcript code');
                                return el ? el.className : 'NO CODE ELEMENT'; })(),
  };

  /* Accordion headers, matched on the text they show. The colour is on the inner span, so `own`
     descends exactly one level here - which is the whole point of the helper. */
  o.acc = {};
  document.querySelectorAll('.transcript [data-hook]').forEach(el => {
    const t = (el.textContent || '').trim();
    const c = own(el);
    if (/Shell \\u00b7 run_shell/.test(t)) o.acc.shell_call = c;
    else if (/Tool Call \\u00b7 read_local_file/.test(t)) o.acc.tool_call = c;
    else if (/Tool Output \\u00b7 run_shell/.test(t)) o.acc.out_ok = c;
    else if (/Tool Output \\u00b7 read_local_file/.test(t)) o.acc.out_err = c;
    else if (/Model Reasoning/.test(t)) o.acc.thinking = c;
  });

  const setTab = t => { S.panel_tab = t; renderPanelBody(); };

  setTab('files');
  /* .p-nm, not .p-name: the row's name div also holds the state PILL, and "modified" is longer than
     "hub.go", so the longest-text rule above would report the pill's colour as the file name's. */
  o.files = {name: col('#panelBody .p-nm'),
             states: Array.from(document.querySelectorAll('#panelBody .p-state'))
                       .map(e => ({t: e.textContent.trim(), c: cs(e)}))};

  setTab('shell');
  o.shell = {};
  document.querySelectorAll('#panelBody .scmd').forEach(el => {
    o.shell[el.classList.contains('shell') ? 'shell' : 'other'] = cs(el);
  });
  o.shell.pill = col('#panelBody .xpill.z');
  o.shell.badBorder = (() => { const el = document.querySelector('#panelBody .scard.bad');
    return el ? getComputedStyle(el).borderLeftColor : 'MISSING'; })();

  setTab('context');
  o.ctx = Array.from(document.querySelectorAll('#panelBody .srow')).map(r => ({
      lab: (r.querySelector('.lab') || {}).textContent,
      swatch: r.querySelector('.dot') ? getComputedStyle(r.querySelector('.dot')).backgroundColor
                                      : null,
      pct: r.querySelector('.pct') ? cs(r.querySelector('.pct')) : null}));
  return o;
"""

doc = B.shell_doc(chrome=CHROME, transcript=TRANSCRIPT, css=CSS)
res = B.run_html(doc, PROBE) or {}
if res.get("THROW"):
    print("THREW:", res["THROW"][:600])
    sys.exit(1)

print("=== 0. the guards every other check depends on ===")
truthy("the renderer's generated stylesheet is in the page", res.get("cssPresent") is True,
       'without it EVERY hue below computes to inherited body text and the whole suite is vacuous - '
       'this is the check that would have caught the harness shipping css: ""')
truthy("the renderer's boot snapshot knows no drawer tag, as in the app",
       RENDERER_SAW_DRAWERS_AT_BOOT is False,
       "the app builds ONE renderer at startup and mints drawer tags during a turn; if this fixture's "
       "renderer already knows a drawer tag, the suite cannot tell a live-refreshing style table from "
       "a frozen snapshot - which is how 32 checks passed on 2026-11-10 while the owner's chat window "
       "showed white tool-call headers")
truthy("a drawer minted after construction still renders coloured",
       'color:#F59E0B' in TRANSCRIPT or 'color:#D29922' in TRANSCRIPT,
       "the shell header's hue has to reach the HTML even though its tag did not exist when the "
       "renderer was built - this is the regression itself, asserted at the source")

print("\n=== 1. chat box: exact hues where the tag table is the only source ===")
c = res.get("chat") or {}
check("inline code carries the tag-table class", c.get("inline_code_class"), "inline_code",
      "the emitted <code> used to be bare, so .inline_code{color:#7DD3FC} matched nothing and every "
      "inline span rendered body-coloured - the one colour the chat box was actually missing")
check("inline code is cyan", hue_family(c.get("inline_code")), "cyan", str(c.get("inline_code")))
check("headings stand out from prose", rgb_of(c.get("h2")), (243, 244, 246),
      "h1/h2/h3 come straight from the tag table; a flattened heading is the regression this guards")
check("a code block is dimmer than prose", rgb_of(c.get("code_block")), (209, 213, 219),
      str(c.get("code_block")))
truthy("a quote is set apart from prose", hue_family(c.get("quote")) == "grey",
       str(c.get("quote")))

print("\n=== 2. chat box: the hues the owner named ===")
x = res.get("acc") or {}
check("a SHELL call reads orange", hue_family(x.get("shell_call")), "orange",
      "the owner's 'shell is in orange'; _ui_tool_call_accordion picks the hue from _tool_kind")
check("a non-shell TOOL call reads blue", hue_family(x.get("tool_call")), "blue",
      "the owner's 'tool call is in blue'")
truthy("shell and tool call are NOT the same hue",
       hue_family(x.get("shell_call")) != hue_family(x.get("tool_call")),
       "if both read the same colour the distinction asked for is not on screen")
check("a successful result reads green", hue_family(x.get("out_ok")), "green", str(x.get("out_ok")))
check("a failed result reads red", hue_family(x.get("out_err")), "red", str(x.get("out_err")))
check("the thinking drawer is light grey", hue_family(x.get("thinking")), "grey",
      "the owner's 'thought is like a gray lighter type color'")
check("an error line reads red", hue_family(c.get("error")), "red", str(c.get("error")))
truthy("a note is quieter than prose", rgb_of(c.get("note")) != rgb_of(c.get("asst_body")),
       "note %s vs body %s" % (c.get("note"), c.get("asst_body")))
truthy("the sender label is chromatic, not body text",
       hue_family(c.get("user_hdr")) in ("blue", "cyan"), str(c.get("user_hdr")))
check("assistant prose stays the body colour", hue_family(c.get("asst_body")), "light",
      "accidentally tinting prose is the other way this can break")

print("\n=== 3. Shell tab: the SAME rule as the transcript, not a second opinion ===")
sh = res.get("shell") or {}
check("a shell command reads orange in the panel too", hue_family(sh.get("shell")), "orange",
      "driven by the `kind` the backend computes, so tab and drawer cannot disagree")
check("a non-shell call reads blue in the panel", hue_family(sh.get("other")), "blue", "")
check("a zero exit code reads green", hue_family(sh.get("pill")), "green", "")
truthy("a failed card keeps a red left border", hue_family(sh.get("badBorder")) == "red",
       str(sh.get("badBorder")))

print("\n=== 4. Files tab ===")
f = res.get("files") or {}
truthy("the file name is chromatic (it is the thing you click)",
       hue_family(f.get("name")) == "blue", str(f.get("name")))
states = {d["t"]: d["c"] for d in (f.get("states") or [])}
check("all three states rendered", len(states), 3, str(states))
truthy("the three states are three DIFFERENT hues", len({hue_family(v) for v in states.values()}) == 3,
       str(states))
truthy("no state pill is the plain meta grey",
       all(hue_family(v) != "grey" for v in states.values()), str(states))

print("\n=== 5. Context tab: each row's share carries its own hue ===")
rows = res.get("ctx") or []
check("all four segments rendered", len(rows), 4, str([r.get("lab") for r in rows]))
mismatch = [r for r in rows if rgb_of(r.get("pct")) != rgb_of(r.get("swatch"))]
truthy("every row's percentage matches its swatch colour", not mismatch,
       str([(r.get("lab"), r.get("swatch"), r.get("pct")) for r in mismatch]))
truthy("the four rows are four DIFFERENT hues",
       len({rgb_of(r.get("pct")) for r in rows}) == 4, str([r.get("pct") for r in rows]))

print("\n=== 6. one classification, two views ===")
truthy("_panel_shell classified both rows", len(SHELL) == 2 and
       {r["name"]: r["kind"] for r in SHELL} == {"run_shell": "shell",
                                                 "read_local_file": "tool"},
      "the rows the tab renders come from the app, so this fails if the backend stops classifying")
truthy("_tool_kind says shell for run_shell and tool for a read",
       app.DeskpilotApp._tool_kind("run_shell") == "shell" and
       app.DeskpilotApp._tool_kind("read_local_file") == "tool", "")
truthy("_tool_kind_color maps shell to the warning hue and a tool to the accent hue",
       a._tool_kind_color("run_shell") == app.COL["warning"] and
       a._tool_kind_color("read_local_file") == app.COL["accent"], "")
truthy("an unknown tool is a tool, not a shell",
       app.DeskpilotApp._tool_kind("mcp_something") == "tool", "")
truthy("transcript and panel agree on the FAMILY (palettes may differ)",
       hue_family(x.get("shell_call")) == hue_family(sh.get("shell")) and
       hue_family(x.get("tool_call")) == hue_family(sh.get("other")),
       "transcript shell %s / panel shell %s; transcript tool %s / panel tool %s"
       % (x.get("shell_call"), sh.get("shell"), x.get("tool_call"), sh.get("other")))

print("\n%s  %d passed, %d failed" % ("ALL GOOD" if not FAIL else "FAILURES", PASS, FAIL))
sys.exit(1 if FAIL else 0)
