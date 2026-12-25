# -*- coding: utf-8 -*-
r"""TranscriptBuffer -> HTML.

This is the ONLY new rendering code in the web port, and it is deliberately thin: the
markdown parsing, table alignment, inline emphasis and streaming behaviour all still
happen in the app's real MarkdownStream, which writes into TranscriptBuffer. This module
just reads the buffer's (text, tags) runs and emits markup.

WHY TAG-DRIVEN AND NOT STRUCTURE-DRIVEN
Tk's transcript has no DOM. A "paragraph" is a run of characters carrying the `body`
tag; a code block is `code_block` on consecutive lines; a table is pre-aligned box-
drawing characters tagged `table_*`. So the faithful translation is: group consecutive
lines by their block-level tag, and emit inline tags as spans. Trying to re-derive
structure from the text would be a second markdown implementation - the exact duplicate-
logic risk this architecture exists to avoid.

THE TAG TABLE IS READ FROM THE APP, NOT COPIED
_style_for() pulls tag_configure() values out of the live widget configuration
(font tuple, foreground, lmargin1, underline, elide) and maps THOSE to CSS. If someone
adds a tag or changes a colour in _configure_text_tags, the web UI follows automatically.
A hardcoded copy here would drift within a week, and the drift would show up as "the web
version looks slightly off", which is the hardest kind of bug to notice.
"""
import functools
import html
import re
from typing import Any, Dict, List, Optional, Tuple

# Block-level tags, in priority order. A line's block type is the first match.
_BLOCK_ORDER = [
    "h1", "h2", "h3",
    "code_block", "table_hdr", "table_row", "table_border",
    "quote", "rule", "error", "dim", "note",
]
_INLINE_TAGS = ("bold", "italic", "inline_code", "link", "strike")
# Tags that only carry colour/weight and should not create their own block.
_SOFT = {"body", "asst_body", "user_hdr", "asst_hdr", "tool_hdr", "tool_body",
         "reason_hdr", "reason_body", "acc_hdr", "acc_body", "thinking",
         "steer", "ts", "dim", "note", "error"}

_FONT_PT = 1.3333          # pt -> px at 96 dpi (Tk points are 1/72 in, CSS px are 1/96)
_CFS_BASE = 13.0           # fallback denominator only; see _css_from_tag
_BASE_TAGS = ("body", "asst_body")   # the app's base text tags, in preference order


def _tag_px(cfg: dict) -> float:
    """Pixel size of one tag's font, or 0.0 if it has none. Tk negative sizes are already
    pixels; positive are points at 96 dpi."""
    fnt = (cfg or {}).get("font")
    if not (isinstance(fnt, (tuple, list)) and len(fnt) > 1):
        return 0.0
    try:
        size = float(fnt[1])
    except Exception:
        return 0.0
    return abs(size) if size < 0 else abs(size) * _FONT_PT


def _tag_base_px(tag_cfg: Dict[str, dict]) -> float:
    """The pixel size the whole tag scale should be measured against.

    Falls back to _CFS_BASE only if the table has no recognisable base tag, which is the old
    (wrong but survivable) behaviour rather than a crash - a renderer that raises takes the whole
    transcript down with it.
    """
    for name in _BASE_TAGS:
        px = _tag_px((tag_cfg or {}).get(name) or {})
        if px > 0:
            return px
    return _CFS_BASE
def _css_from_tag(cfg: Dict[str, Any], base_px: float) -> Dict[str, str]:
    """Translate one Tk tag_configure() dict into CSS declarations."""
    out: Dict[str, str] = {}
    fnt = cfg.get("font")
    fam = size = None
    weight = style = ""
    if isinstance(fnt, (tuple, list)) and fnt:
        fam = str(fnt[0])
        try:
            size = float(fnt[1])
        except Exception:
            size = None
        if len(fnt) > 2:
            for tok in fnt[2:]:
                t = str(tok).lower()
                if t in ("bold", "normal"):
                    weight = t
                elif t in ("italic", "roman"):
                    style = t if t == "italic" else ""
        if size is not None:
            # Tk negative sizes are already pixels; positive are points.
            px = abs(size) if size < 0 else abs(size) * _FONT_PT
            # Emit RELATIVE to --cfs (the chat font size setting), never absolute px: an
            # inline `font-size:20px` outranks the sheet's `.transcript{font-size:var(--cfs)}`
            # and silently makes that setting inert. _CFS_BASE is the default of
            # chat_font_size, so at the default this reproduces the old pixel sizes
            # exactly - it only starts to differ once the user moves the control.
            # Divide by the tag table's OWN base, never by a constant. The Tk sizes here
            # already carry FONT_DELTA (ui_font_size - FONT_BASE), so normalising by a fixed
            # 13 baked ui_font_size into every ratio: at ui 16 the body tag came out 1.6410,
            # and the chat rendered 64% larger than the composer while chat_font_size only
            # scaled the error. base_px is that same body size, so the base tag lands on
            # ratio 1.0000 - chat text IS --cfs - and every other tag keeps its proportion.
            # A zero base would divide by zero. Emit no size rather than raise: a renderer that
            # throws takes the whole transcript down with it, and a tag that simply inherits the
            # container's size is a graceful degradation.
            if base_px > 0:
                out["font-size"] = "calc(var(--cfs) * %.4f)" % (px / base_px)
        if fam:
            low = fam.lower()
            mono = any(k in low for k in ("consolas", "mono", "cascadia", "courier"))
            out["font-family"] = ('"Cascadia Mono","Consolas",monospace' if mono
                                  else 'system-ui,"Segoe UI",sans-serif')
    if weight:
        out["font-weight"] = weight
    if style:
        out["font-style"] = style
    fg = cfg.get("foreground")
    if fg and str(fg).strip():
        out["color"] = str(fg)
    if cfg.get("underline"):
        out["text-decoration"] = "underline"
    overstrike = cfg.get("overstrike")
    if overstrike and str(overstrike) not in ("", "0", "false", "False"):
        out["text-decoration"] = (out.get("text-decoration", "") + " line-through").strip()
    lm = cfg.get("lmargin1") or cfg.get("lmargin2")
    try:
        if lm:
            out["padding-left"] = "%.1fpx" % float(lm)
    except Exception:
        pass
    bg = cfg.get("background")
    if bg and str(bg).strip():
        out["background-color"] = str(bg)
    return out


def _decl(d: Dict[str, str]) -> str:
    """CSS declarations for one tag.

    Values are quote-normalised because a Tk font family is a real string that can
    contain double quotes, and this output goes inside a style="..." attribute: an
    unescaped " closes the attribute early and the browser silently drops the rest of
    the declaration. Observed in the first real render - font-family came out as
    system-ui,"Segoe UI" and the rule truncated. Single quotes are valid CSS here.
    """
    return ";".join("%s:%s" % (k, str(v).replace('"', "'"))
                   for k, v in d.items() if v)


# C7: the blocks a user may quote back at the model. Assistant-authored prose only.
# Deliberately NOT included:
#   "body"     - that is the USER's own text (render_user_message tags it "body"), and quoting
#                your own message back at the model is noise that looks like it is working.
#   acc_*      - tool drawers. A raw tool dump pasted into the composer is not a quote.
#   reason_*   - the thinking drawer, not the reply.
#   dim/note/error/marker/managed - chrome: timestamps, notes, error banners.
#   tables     - a box-drawing grid quoted as text is unreadable.
_QUOTABLE = frozenset({"asst_body", "h1", "h2", "h3", "h4", "h5", "h6"})

# The role split the transcript bubbles need. A line belongs to the USER if it carries the tags
# render_user_message writes ("user_hdr" for the name, "body" for the text). Everything else -
# asst_body, the accordion drawers, reasoning, headings, code, tables, notes - is model-side, which
# is the asymmetry the design asks for: your turns in a bubble on the right, everything the model
# produced flush left with no bubble.
# ⚠ "body" is NOT exclusive to user turns: _render_welcome writes its greeting with ["body"] too,
# so a bare body line is ambiguous and the header above it decides (see the role logic in render()).
# That mis-bubbled the welcome greeting onto the right as a user turn - owner 2026-11-13.
_USER_TAGS = frozenset({"user_hdr", "body"})

# Tk tag name -> (html element, css class). Anything not listed renders as a div
# carrying the tag name as its class, which is still a block element - never an
# unknown inline tag.
_BLOCK_ELEMENT = {
    "body": ("div", "body"),
    "asst_body": ("div", "asst_body"),
    "user_hdr": ("div", "user_hdr"),
    "asst_hdr": ("div", "asst_hdr"),
    "dim": ("div", "dim"),
    "error": ("div", "error"),
    "note": ("div", "note"),
    "marker": ("div", "marker"),
    "managed": ("div", "managed"),
    "reason_hdr": ("div", "reason_hdr"),
    "reason_body": ("div", "reason_body"),
    "h1": ("h1", "h1"),
    "h2": ("h2", "h2"),
    "h3": ("h3", "h3"),
    "h4": ("h4", "h4"),
    "h5": ("h5", "h5"),
    "h6": ("h6", "h6"),
}


# ── C9: syntax highlighting ────────────────────────────────────────────────────────
# Optional by design. The renderer must still work with pygments absent (the installer bundles a
# hardcoded dependency list, so a missing pygments is a real possibility on an existing machine), and
# it must degrade to today's plain <pre> rather than to no code block at all.
try:
    from pygments import highlight as _pyg_highlight
    from pygments.formatters import HtmlFormatter as _PygFormatter
    from pygments.lexers import get_lexer_by_name as _pyg_lexer
    from pygments.util import ClassNotFound as _PygNotFound
    _HAVE_PYGMENTS = True
    # nowrap: emit only the token spans, so the result drops inside the renderer's own <pre>.
    # classprefix: every class is tok-<type>, which cannot collide with the tag-derived classes the
    # renderer already emits (body, dim, inline_code, ...).
    _TOKEN_FMT = _PygFormatter(nowrap=True, classprefix="tok-")
except Exception:                                          # noqa: BLE001
    _pyg_highlight = _pyg_lexer = _PygFormatter = _PygNotFound = None
    _HAVE_PYGMENTS = False
    _TOKEN_FMT = None

# Lexer lookups are memoised INCLUDING the misses. pygments' get_lexer_by_name() runs a fuzzy match
# across every lexer when a name misses - measured at 63.8 ms versus 0.008 ms for a hit - and the
# language tag reaching here comes from MarkdownStream's allow-list, so a miss should be impossible.
# Caching None keeps a hand-built buffer (or a future allow-list edit) from paying it repeatedly on
# the render path, which runs at up to 20 Hz while streaming.
_LEXERS: Dict[str, Any] = {}

# Languages whose INTENT the tag must keep but which pygments has no lexer alias for. svg is the
# case: C8 offers "render" on an svg block, so the tag has to say svg, while colouring it is the xml
# lexer's job. Kept separate from the allow-list so the two concerns stay independent.
_LEXER_ALIAS = {"svg": "xml"}


def _lexer_for(lang: str):
    if not lang or not _HAVE_PYGMENTS:
        return None
    if lang in _LEXERS:
        return _LEXERS[lang]
    try:
        lx = _pyg_lexer(_LEXER_ALIAS.get(lang, lang))
    except Exception:                                       # noqa: BLE001
        lx = None
    _LEXERS[lang] = lx
    return lx


def _highlight_code(text: str, lang: str) -> str:
    """Highlighted inner HTML for one code block, or "" to fall back to plain text.

    nowrap=True so the result drops straight inside the existing <pre> - the block keeps its class,
    its data-quote attribute (C7 selection quoting reads the element's text, which is unchanged) and
    the copy button the shell attaches to every <pre>.

    Every failure returns "" rather than raising: a lexer that chokes on odd input must cost the
    colour, never the code block. pygments escapes its own output, so no caller-side escaping here.
    """
    if not text or not lang or not _HAVE_PYGMENTS:
        return ""
    lx = _lexer_for(lang)
    if lx is None:
        return ""
    try:
        return _pyg_highlight(text, lx, _TOKEN_FMT)
    except Exception:                                       # noqa: BLE001
        return ""


_LANG_PREFIX = "lang_"


def _block_lang(tags) -> str:
    """The canonical language carried by a code line's tags, or ""."""
    for t in tags or ():
        if t.startswith(_LANG_PREFIX):
            return t[len(_LANG_PREFIX):]
    return ""


# Token palette, generated FROM pygments rather than transcribed, so a pygments upgrade cannot
# silently desync the colours from the classes it emits. Scoped under .code_block and duplicated for
# the light theme, because the dark palette is unreadable on the light surface.
_TOKEN_CSS = ""


def _only_token_rules(defs: str) -> str:
    """Keep ONLY the `.code_block .tok-*` rules from a generated style sheet.

    get_style_defs() also emits a bare `.code_block { background; color }` and a global
    `pre { line-height: 125% }`. Both are regressions here, and the colour suite caught the first:
    the block's own colour belongs to the app's tag table, which BOTH sinks share - letting a
    generated rule override it makes the web build colour code differently from Tk, which is the one
    thing the one-renderer-two-sinks design forbids. The global `pre` rule would also have restyled
    every markdown table. Token spans are the only thing this feature is allowed to colour.
    """
    return "\n".join(ln for ln in defs.splitlines()
                     if ln.startswith(".code_block .")
                     or ln.startswith('html[data-theme="light"] .code_block .'))


def _token_css() -> str:
    global _TOKEN_CSS
    if _TOKEN_CSS or not _HAVE_PYGMENTS:
        return _TOKEN_CSS
    try:
        # classprefix MUST match _TOKEN_FMT. The first version built these formatters without it, so
        # the CSS targeted .k while the HTML emitted class="tok-k" - every rule dead, every block
        # uncoloured, and nothing would have raised. The suite now asserts that every class the
        # renderer emits has a rule that matches it.
        dark = _PygFormatter(style="native", classprefix="tok-").get_style_defs(".code_block")
        light = _PygFormatter(style="default", classprefix="tok-").get_style_defs(".code_block")
        # Re-scope the light rules under the theme selector the shell already sets.
        light = "\n".join(
            ("html[data-theme=\"light\"] " + ln) if ln.startswith(".code_block") else ln
            for ln in light.splitlines())
        # v1.2.161: two resets between the tables. (1) No token is underlined: "native" underlines
        # namespace names (.tok-nn), which made `pathlib` in an import look like a link. (2) In the
        # light theme every token first INHERITS, so a class only the dark table colours (plain
        # names, .tok-n = #D0D0D0) cannot stay near-white on the light block; the light rules,
        # being later at the same specificity, still win wherever they define a colour.
        resets = ('.code_block [class^="tok-"]{text-decoration:none}\n'
                  'html[data-theme="light"] .code_block [class^="tok-"]{color:inherit}')
        _TOKEN_CSS = ("/* C9: generated from pygments at import; do not hand-edit. */\n"
                      + _only_token_rules(dark) + "\n" + resets + "\n"
                      + _only_token_rules(light))
    except Exception:                                       # noqa: BLE001
        _TOKEN_CSS = ""
    return _TOKEN_CSS


# ── links ───────────────────────────────────────────────────────────────────────
# v1.2.157 (owner: "there is no way to click it"): every address in the chat opens - in text, inline
# code, code blocks, tables and tool output. deskpilot.py imports find_links, so there is ONE answer
# to what a link is. A named link, [label](address), and a table cell carry their address on an
# "href:" tag, because the text on screen is not the address there.
HREF_TAG = "href:"
_CH = r"[^\s<>\"'()\[\]{}\\`\u2018-\u201f\u2026\u2502\x00-\x1f]"
LINK_PATTERN = (r"(?:\b[hH][tT][tT][pP][sS]?://(?=\w)|(?<![\w@/.\-])www\.(?=[\w\-]+\.[a-zA-Z]))"
                r"(?:" + _CH + r"|\(" + _CH + r"*\))+")
_LINK_RE = re.compile(LINK_PATTERN)
_HREF_OK = re.compile(r"https?://[^\s<>\"'()\[\]{}\x00-\x1f]+", re.I)
_TEMPLATE = re.compile(r"[{\[]|<(?!/|br)")


def find_links(text: str) -> List[Tuple[int, int, str]]:
    """(start, end, href) for each web address in `text`. http(s) only: nothing else is ever a link.

    An address that was cut short ("https://a.b/lon...") or is a template ("http://{host}") is left
    as text, because opening it would go to the wrong place.
    """
    if "://" not in text and "www." not in text:
        return []
    out = []
    for m in _LINK_RE.finditer(text):
        raw, after = m.group(0), text[m.end():m.end() + 3]
        url = raw.rstrip(".,;:!?*")
        host = re.split(r"[/?#]", url.split("://", 1)[-1], maxsplit=1)[0]
        if (after[:1] == "\u2026" or raw.endswith("...") or not host or "$" in host
                or (raw[-1] in "/:=.-&?_$" and _TEMPLATE.match(after))):
            continue
        href = (url if "://" in url[:8] else "https://" + url).replace("(", "%28").replace(")", "%29")
        out.append((m.start(), m.start() + len(url), href))
    return out


def _tag_href(tags) -> str:
    """The address a named link or table cell carries. Checked again here, whatever wrote the tag."""
    h = next((t[len(HREF_TAG):] for t in tags if t.startswith(HREF_TAG)), "")
    return h if _HREF_OK.fullmatch(h) else ""


def _anchor(href: str, inner: str, css: str) -> str:
    # draggable=false so text can still be selected by dragging across a link. The title shows where
    # a named link really goes.
    h = html.escape(href, quote=True)
    return '<a href="%s" data-link="1" draggable="false" title="%s" style="text-decoration:none;%s">%s</a>' % (
        h, h, css, inner)


_CODE_LINK = "color:inherit;text-decoration:underline dotted"


@functools.lru_cache(maxsize=4096)
def _linkify(text: str, css: str) -> str:
    """Plain text -> escaped HTML with its addresses clickable."""
    parts, pos = [], 0
    for a, b, href in find_links(text):
        parts += [html.escape(text[pos:a]), _anchor(href, html.escape(text[a:b]), css)]
        pos = b
    return "".join(parts) + html.escape(text[pos:])


@functools.lru_cache(maxsize=256)      # the whole chat is redrawn many times a second
def _linkify_html(markup: str) -> str:
    """The same for highlighted code, where colour spans may cut an address into pieces."""
    bits = [(p, p.startswith("<")) for p in re.split(r"(<[^>]+>)", markup) if p]
    links = find_links("".join(html.unescape(p) for p, tag in bits if not tag))
    out, at = [], 0
    for p, tag in bits:
        if tag:
            out.append(p)
            continue
        t = html.unescape(p)
        pos = 0
        for a, b, href in links:
            a, b = max(a - at, pos), min(b - at, len(t))
            if a < b:
                out += [html.escape(t[pos:a]), _anchor(href, html.escape(t[a:b]), _CODE_LINK)]
                pos = b
        out.append(html.escape(t[pos:]))
        at += len(t)
    return "".join(out)


class HtmlRenderer:
    """Render a TranscriptBuffer into an HTML fragment.

    `tag_cfg` is the buffer's tag_configure() table, i.e. whatever
    _configure_text_tags() set up. Pass the app's real one.
    """

    def __init__(self, tag_cfg: Dict[str, dict], base_px: float = 0.0, *, stream_boundaries=False):
        self._stream_boundaries = stream_boundaries
        self.cfg = tag_cfg or {}
        # Tag configuration is READ LIVE at render time, not snapshotted. _add_accordion
        # mints a fresh tag per drawer (acc_<id>_hdr / acc_<id>_body) and
        # _toggle_accordion flips elide on it afterwards, so a snapshot taken at boot
        # would know nothing about any drawer that exists - every tool call would render
        # permanently expanded, which is exactly the regression this class exists to
        # avoid. self.cfg stays as the base for stylesheet().
        self._live: Dict[str, dict] = dict(self.cfg)
        self._binds: Dict[Tuple[str, str], Any] = {}
        # Derive the base from the tag table itself rather than trusting a caller-supplied
        # number: `body` is the tag the whole scale is measured against, and reading it back
        # means a change to FONT_BASE/FONT_DELTA cannot silently re-inflate the transcript.
        self.base_px = float(base_px) if base_px else _tag_base_px(self.cfg)
        self._styles: Dict[str, str] = {}
        self._refresh_styles(self.cfg)
        # stylesheet() ships THIS boot-size table, not the live one. Accordion tags are minted per
        # drawer and the emitted HTML carries the generic .acc_hdr / .acc_body classes, so a
        # per-drawer rule could never match anything - it is dead weight. Refreshing _styles per
        # render (below) would otherwise grow the shipped CSS by ~130 bytes per drawer: measured at
        # 80,019 chars / 619 rules on a 300-drawer chat, against 19 rules for the boot table.
        self._boot_styles = dict(self._styles)

    def _refresh_styles(self, table: Dict[str, dict]) -> None:
        """Rebuild the tag -> CSS-declaration table from `table`.

        ⚠ Called from render() as well as __init__, and that is the whole story. The app builds ONE
        renderer at startup (web_main._init_ui) and mints accordion tags per drawer during a turn
        (`_add_accordion` -> acc_<id>_hdr / acc_<id>_body). A table built once at boot therefore knew
        nothing about any drawer that exists, and the span emitter filters tags by membership in it
        (`t in self._styles`), so EVERY tool call, tool output and reasoning header rendered with no
        colour at all - white text on the body colour - while the collapse/expand logic, which reads
        the live table, kept working. Elision was live and colour was not, which is why this survived
        every existing check.

        Rebuilt rather than memoised per tag: `_ui_tool_output_accordion` RE-COLOURS an existing tag
        when the result lands (amber while running -> green/red when finished), so a cached style
        would freeze the first colour and show a running command as still running forever.
        """
        self._styles = {}
        for name, c in (table or {}).items():
            # self.base_px, NOT the base_px parameter: the derivation above is what makes the
            # ratio correct, and passing the raw argument here silently ignored it (with the new
            # 0.0 default that is a ZeroDivisionError rather than the old subtle wrongness).
            css = _css_from_tag(c, self.base_px)
            if css:
                self._styles[name] = _decl(css)

    # ── elision ───────────────────────────────────────────────────────────
    @staticmethod
    def _truthy(v: Any) -> bool:
        return str(v).strip().lower() not in ("", "0", "false", "none", "no")

    def _elided(self, tags: Tuple[str, ...]) -> bool:
        """Would Tk hide these characters? elide on ANY of the run's tags does it."""
        for t in tags:
            c = self._live.get(t) or self.cfg.get(t) or {}
            if self._truthy(c.get("elide")):
                return True
        return False

    # ── inline ────────────────────────────────────────────────────────────
    def _inline(self, text: str, tags: Tuple[str, ...], plain: bool = False) -> str:
        """`plain` is a drawer's header: a click there opens the drawer, so it holds no links."""
        css = self._styles.get("link", "")
        href = "" if plain else _tag_href(tags)
        s = html.escape(text) if plain or href else _linkify(text, css)
        # Wrap innermost-first so <b><i>x</i></b> nests the way Tk's priorities do.
        order = ["inline_code", "italic", "bold", "strike"]
        for t in order:
            if t in tags:
                el = {"inline_code": "code", "italic": "em",
                      "bold": "strong", "strike": "s"}[t]
                # The tag name rides on as a CLASS so the generated stylesheet can reach it. `.inline_code`
                # carries the Tk tag table's cyan (#7DD3FC), and `inline_code` is deliberately not in the
                # block's `extra` style string because it becomes an element rather than a declaration -
                # so with a bare `<code>` nothing matched that rule and every inline code span rendered
                # body-coloured. That was the one colour the chat box was actually missing.
                s = '<%s class="%s">%s</%s>' % (el, t, s, el)
        cls = [t for t in tags if t in self._styles and t not in _BLOCK_ORDER]
        extra = ";".join(self._styles[t] for t in cls
                         if t not in ("bold", "italic", "inline_code", "strike", "link"))
        if href:
            s = _anchor(href, s, css)
        if "turn_time" in tags:
            return '<span class="turn-time">%s</span>' % s
        if "turn_stats" in tags:
            warning = " has-warning" if "unresolved:" in text else ""
            return '<span class="turn-stats%s">%s</span>' % (warning, s)
        if extra:
            return '<span style="%s">%s</span>' % (extra, s)
        return s

    # ── block assembly ────────────────────────────────────────────────────
    @staticmethod
    def _line_tag(runs: List[Tuple[str, Tuple[str, ...]]]) -> List[dict]:
        """Split the buffer's runs into lines: [{text, tags, marker}]."""
        lines: List[dict] = []
        cur_text: List[str] = []
        cur_tags: Tuple[str, ...] = ()
        for text, tags in runs:
            i = 0
            while i < len(text):
                nl = text.find("\n", i)
                piece = text[i:] if nl < 0 else text[i:nl]
                if piece:
                    # A run's tags REPLACE the line's for its own span; we keep the
                    # FIRST run's tags as the line's identity (that is what carries
                    # body/asst_body/code_block) and store the pieces for inline use.
                    lines.append({"kind": "span", "text": piece, "tags": tuple(tags)})
                    if not cur_tags:
                        cur_tags = tuple(tags)
                if nl >= 0:
                    lines.append({"kind": "nl", "text": "\n", "tags": tuple(tags)})
                    cur_tags = ()
                    i = nl + 1
                else:
                    i = len(text)
        return lines

    def render(self, buf: Any) -> str:
        """Full buffer -> HTML. Reads the buffer's CURRENT tag table (see __init__)."""
        try:
            self._live = buf.tag_map()
            # The style table has to follow the live tag table for the same reason elision does: see
            # _refresh_styles. Without this, drawers minted after startup render uncoloured.
            self._refresh_styles(self._live)
            # Tag bindings too: an accordion header is only recognisable as clickable by
            # asking the sink whether anything is bound to <Button-1> on its tag.
            self._binds = dict(getattr(buf, "_tag_binds", {}) or {})
        except Exception:
            pass
        runs = buf.runs()
        if not self._stream_boundaries or len(runs) < 32:
            self._history = None
            return self._emit(runs, buf)
        # A visible user header starts a new turn even after another user
        # turn. Never split a line, Markdown block or an assistant drawer.
        for i in range(len(runs)-1, 0, -1):
            if "user_hdr" in runs[i][1] and runs[i-1][0].endswith("\n"):
                break
        else:
            self._history = None
            return self._emit(runs, buf)
        tail = self._emit(runs[i:], buf)
        if not tail.startswith('<div class="turn user"><div class="user_hdr"'):
            self._history = None
            return self._emit(runs, buf)
        # Compare actual inputs, including mutable drawer properties and
        # embeds. A version alone cannot identify an unchanged prefix.
        embeds = tuple(self._embed_html(("e",), {"e": rec})
                       for rec in getattr(buf, "embedded", lambda: [])())
        activity = tuple((name, str(cfg["activity"])) for name, cfg in self._live.items()
                         if "activity" in cfg)
        key = (id(buf), runs[:i], self._live, self._styles, self._binds, embeds, activity)
        cache = getattr(self, "_history", None)
        if cache is None or key != cache[0]:
            prefix = self._emit(runs[:i], buf)
            self._history = (key, prefix + "\n<!--dp-turn-->" if prefix else "")
        return self._history[1] + tail

    def _emit(self, runs: List[Tuple[str, Tuple[str, ...]]], buf: Any) -> str:
        # Embedded objects are recorded as zero-width marker runs tagged
        # __embedded_<id>__, so that tag is the only way to find the record again.
        embeds: Dict[str, Any] = {}
        for rec in getattr(buf, "embedded", lambda: [])():
            embeds["__embedded_%d__" % id(rec)] = rec
        spans = self._line_tag(runs)
        # group spans into lines
        lines: List[dict] = []
        cur: dict = {"spans": [], "tags": ()}
        for sp in spans:
            if sp["kind"] == "nl":
                # Keep the terminator's tags: a span-less line can only be tested for
                # elision through them (see _line_hidden).
                cur["nl_tags"] = sp["tags"]
                lines.append(cur)
                cur = {"spans": [], "tags": ()}
            else:
                if not cur["tags"]:
                    cur["tags"] = sp["tags"]
                cur["spans"].append(sp)
        if cur["spans"]:
            lines.append(cur)

        # Blocks are collected as (role, html) and grouped at the end, so a run of consecutive
        # same-role blocks becomes ONE bubble. Grouping after the fact rather than inside the loop
        # keeps the block rules (code fences, tables, quotes) exactly as they were - they emit into
        # the same list and cannot tell they are being grouped.
        out: List[tuple] = []
        # Role of the most recent header line, so an ambiguous `body` line can inherit it.
        # "user" matches the pre-existing default for a body line that precedes any header.
        last_hdr = "user"
        i = 0
        while i < len(lines):
            ln = lines[i]
            tags = ln["tags"]
            role = "user" if _USER_TAGS & set(tags) else "asst"
            # "body" is shared: user text and the welcome greeting both use it, so a bare body
            # line takes the role of the nearest header above it. user_hdr / asst_hdr are the
            # only lines that write a header, and every assistant reply begins with asst_hdr
            # (render_markdown_full and _begin_assistant_block both do), so the header is the
            # ground truth and body is just the ambiguous case. Default "user" preserves the old
            # behaviour for a body line that appears before any header at all.
            # ⚠ Only `body` is disambiguated here. `dim` deliberately keeps its own role: the
            # timestamp line render_user_message writes is `dim`, and it renders left of the
            # bubble - inheriting would drag it right and change a layout the owner approved.
            if "user_hdr" in tags:
                last_hdr = "user"
            elif "asst_hdr" in tags:
                last_hdr = "asst"
            elif "body" in tags:
                role = last_hdr
            # A line whose every span is elided takes up NO display line in Tk (measured:
            # count(...,'displaychars') returns None for it). Emitting an empty <div> for
            # it would leave a blank row where Tk shows nothing, so collapsed drawers
            # would look like gaps between paragraphs. Omit the line entirely.
            if self._line_hidden(ln):
                i += 1
                continue
            block = next((b for b in _BLOCK_ORDER if b in tags), None)
            if block in ("code_block",):
                j = i
                body: List[str] = []
                raw_lines: List[str] = []
                lang = _block_lang(tags)
                embeddable = True
                while j < len(lines) and "code_block" in lines[j]["tags"] \
                        and not self._line_hidden(lines[j]):
                    body.append(self._line_html(lines[j], raw=True,
                                                embeds=embeds))
                    # Gather the UNESCAPED text as well. pygments escapes its own output, so feeding
                    # it _line_html's already-escaped text would print &amp;amp;.
                    raw_lines.append("".join(sp["text"] for sp in lines[j]["spans"]))
                    if any("\x00" in sp["text"] for sp in lines[j]["spans"]):
                        embeddable = False      # an embedded marker inside code: keep old path
                    j += 1
                hl = ""
                if embeddable and lang:
                    code = "\n".join(raw_lines)
                    hl = _highlight_code(code, lang)
                    if hl and find_links(code):
                        hl = _linkify_html(hl)
                # C8: data-lang is what lets the shell offer "view" on an svg/html block without
                # re-parsing the fence. lang comes from the allow-list in deskpilot.py, but it is
                # read back off the buffer, so a hand-built buffer could carry anything - escape it
                # rather than trusting the producer.
                attr = (' data-lang="%s"' % html.escape(lang, quote=True)) if lang else ""
                out.append((role, '<pre class="code_block" data-quote="1"%s>%s</pre>'
                            % (attr, hl or "\n".join(body))))
                i = j
                continue
            if block in ("table_hdr", "table_row", "table_border"):
                j = i
                body = []
                block_lines = []
                while j < len(lines) and ({"table_hdr", "table_row", "table_border"}
                                          & set(lines[j]["tags"])) \
                        and not self._line_hidden(lines[j]):
                    body.append(self._line_html(lines[j], raw=True,
                                                embeds=embeds))
                    block_lines.append(lines[j])
                    j += 1
                # v1.2.161: a real <table>. The box-drawn grid stays the fallback for anything
                # that does not parse as one (it is still exactly what Tk draws).
                tbl = self._table_html(block_lines)
                out.append((role, tbl or '<pre class="mdtable">%s</pre>' % "\n".join(body)))
                i = j
                continue
            if block == "quote":
                j = i
                body = []
                while j < len(lines) and "quote" in lines[j]["tags"] \
                        and not self._line_hidden(lines[j]):
                    body.append(self._line_html(lines[j], embeds=embeds))
                    j += 1
                out.append((role, '<blockquote data-quote="1">%s</blockquote>'
                            % "<br>".join(body)))
                i = j
                continue
            if block in ("h1", "h2", "h3"):
                out.append((role, self._wrap_block(block,
                                                   self._line_html(ln,
                                                                   embeds=embeds), ln)))
                i += 1
                continue
            if block in ("rule",):
                out.append((role, '<hr class="rule">'))
                i += 1
                continue
            text = self._line_html(ln, embeds=embeds)
            if not text.strip():
                # Tk renders an empty line as vertical space; a blank <p> is the
                # closest equivalent and keeps the paragraph rhythm identical.
                out.append((role, '<div class="blank"></div>'))
            elif block in ("error", "dim", "note"):
                out.append((role, self._wrap_block(block, text, ln)))
            else:
                cls = "asst_body" if "asst_body" in tags else (
                    "user_hdr" if "user_hdr" in tags else (
                        "dim" if "dim" in tags else "body"))
                # Accordion headers carry acc_*_hdr, which is NOT in _BLOCK_ORDER, so
                # they arrive here rather than through the h1/h2/h3 branch. The hook has
                # to be applied on this path too or no drawer is ever clickable.
                out.append((role, self._wrap_block(cls, text, ln)))
            i += 1
        return self._group_turns(out, self._stream_boundaries)

    @staticmethod
    def _group_turns(blocks: List[tuple], stream=False) -> str:
        """Wrap runs of same-role blocks in one .turn container.

        A blank line is SPACING, not content, and it sits between a user turn and the reply that
        follows it. Left to its own role it would open a bubble, close it, and reopen it - so blanks
        join the group they follow and are emitted after it, keeping them outside the bubble where
        they belong. Nothing is added, removed or reordered: this only inserts wrapper divs.
        """
        parts: List[str] = []
        role: Optional[str] = None
        group: List[str] = []
        pending_blank: List[str] = []

        def flush() -> None:
            if not group:
                return
            # Only split between complete renderer-owned siblings. User content
            # is escaped, so it cannot introduce these comment delimiters.
            joiner = "\n<!--dp-block-->" if stream and role == "asst" else "\n"
            parts.append('<div class="turn %s">%s</div>' % (role, joiner.join(group)))
            del group[:]

        for r, html in blocks:
            if html == '<div class="blank"></div>':
                pending_blank.append(html)
                continue
            if r != role or (r == "user" and html.startswith('<div class="user_hdr"')):
                flush()
                parts.extend(pending_blank)   # spacing belongs BETWEEN turns, not inside one
                del pending_blank[:]
                role = r
            group.extend(pending_blank)
            del pending_blank[:]
            group.append(html)
        flush()
        parts.extend(pending_blank)
        return ("\n<!--dp-turn-->" if stream else "\n").join(parts)

    def _line_hidden(self, ln: dict) -> bool:
        """True when Tk would display nothing for this line.

        Only spans with actual characters count. A line made purely of the zero-width
        embedded-object marker has no visible text either way, and treating it as hidden
        would drop the object's own markup.
        """
        if not ln["spans"]:
            # A line with no characters of its own: the blank between two paragraphs.
            # In Tk the elide tag covers the NEWLINE characters too, so collapsing a
            # drawer removes these lines' vertical space completely. The renderer used to
            # emit <div class="blank"> for every one of them (~25px at a 13px chat font),
            # so a collapsed reasoning section with a dozen paragraph breaks left several
            # hundred pixels of phantom gap under "Thought for 4.8s" - the bug this fixes.
            # Ask the line's own terminator: _line_tag gives the nl entry the tags of the
            # run it came from, which the grouping loop used to throw away.
            return self._elided(ln.get("nl_tags") or ())
        seen_text = False
        for sp in ln["spans"]:
            if not sp["text"] or sp["text"] == "\x00":
                continue
            seen_text = True
            if not self._elided(sp["tags"]):
                return False
        return seen_text

    def _clickable_tag(self, ln: dict) -> str:
        """The tag on this line that has a <Button-1> binding, if any.

        This is how accordions work here. _add_accordion calls
        tag_bind(hdr_tag, "<Button-1>", handler) on the sink; the buffer records it, the
        page gets a data-hook attribute, and a click asks the app to run its OWN handler.
        No collapse logic is duplicated in JS - which matters, because the real handler
        also keeps _archive_expanded in sync, and a JS-only version would make a drawer
        forget it was collapsed on the next reload.
        """
        for sp in ln["spans"]:
            for t in sp["tags"]:
                if (t, "<Button-1>") in self._binds:
                    return t
        return ""

    def _wrap_block(self, tag: str, inner: str, ln: dict) -> str:
        """Wrap a line in a REAL html element.

        The Tk sink's tag names are NOT html element names. Emitting
        <asst_body class="asst_body"> makes the browser treat the line as an
        unknown INLINE element, so every transcript line runs together into one
        wall of text - and <body class="body"> inside a <div> is dropped by the
        parser outright. Map the tag to a block element instead.
        """
        hook = self._clickable_tag(ln)
        attr = ' data-hook="%s"' % hook if hook else ""
        el, cls = _BLOCK_ELEMENT.get(tag, ("div", tag))
        if tag.startswith("acc_"):
            cls = "acc_hdr" if tag.endswith("_hdr") else "acc_body"
        if hook:
            cls += " clickable"
            # Only tags supplied by the native tool renderer can become
            # activity rows. Never classify a tool by parsing chat text.
            meta = self._live.get(hook, {}).get("activity")
            if hook.startswith("acc_") and isinstance(meta, dict):
                for key in ("tool", "tool-id", "kind", "state", "ref", "label", "detail", "duration"):
                    if key in meta:
                        attr += ' data-%s="%s"' % (key, html.escape(str(meta[key]), quote=True))
        # data-quote is what the selection popover keys on: a selection may only be quoted when
        # it starts AND ends inside one such element, so the attribute has to sit on the block.
        if tag == "user_hdr":
            for t in ln["tags"]:
                if t.startswith("prompt_source:"):
                    attr += ' data-prompt="%s"' % html.escape(t.partition(":")[2], quote=True)
                elif t.startswith("auto_review:"):
                    attr += ' data-review-id="%s"' % html.escape(t.partition(":")[2], quote=True)
        if tag in _QUOTABLE:
            attr += ' data-quote="1"'
        return '<%s class="%s"%s>%s</%s>' % (el, cls, attr, inner, el)

    def _table_cells(self, ln: dict) -> List[Tuple[str, str]]:
        """One grid line -> [(cell_html, padded_cell_text)], split at the │ column bars.

        Split per SPAN, not on the line's text, so a cell keeps its link tags (a named link's
        address rides on an href: tag, not in the text)."""
        cells: List[List[Tuple[str, Tuple[str, ...]]]] = []
        cur: Optional[List[Tuple[str, Tuple[str, ...]]]] = None
        for sp in ln["spans"]:
            parts = sp["text"].rstrip("\n").split("│")
            for k, part in enumerate(parts):
                if k:                       # crossed a bar: close the cell, open the next
                    if cur is not None:
                        cells.append(cur)
                    cur = []
                if cur is not None and part:
                    cur.append((part, sp["tags"]))
        out = []
        for c in cells:
            text = "".join(t for t, _ in c)
            inner = self._line_html({"spans": [{"text": t, "tags": tg} for t, tg in c],
                                     "tags": ln["tags"]}, raw=True)
            out.append((inner.strip(), text))
        return out

    def _table_html(self, block_lines: List[dict]) -> str:
        """v1.2.161: the grid lines of one Markdown table -> a real <table>, or "" if they
        do not parse as one. Continuation lines (a long cell wrapped inside its column) are
        joined back onto their row: only a row's first line carries table_rowstart."""
        rows: List[dict] = []
        widths: List[int] = []
        for ln in block_lines:
            tags = set(ln["tags"])
            if not ({"table_hdr", "table_row"} & tags):
                continue                                  # a border line
            cells = self._table_cells(ln)
            if not cells:
                continue
            hdr = "table_hdr" in tags
            if not widths:
                widths = [max(0, len(t) - 2) for _, t in cells]
            new_row = ("table_rowstart" in tags or not rows or rows[-1]["hdr"] != hdr
                       or len(rows[-1]["cells"]) != len(cells))
            if new_row:
                rows.append({"hdr": hdr, "cells": [[h] if h else [] for h, _ in cells],
                             "texts": [t for _, t in cells], "full": []})
                rows[-1]["full"] = [len(t.strip()) >= max(1, len(t) - 2) for _, t in cells]
                continue
            r = rows[-1]
            for ci, (h, t) in enumerate(cells):
                if not h:
                    continue
                # A piece that filled its column was cut mid-word: rejoin it with no space.
                if r["cells"][ci] and not r["full"][ci]:
                    r["cells"][ci].append(" ")
                r["cells"][ci].append(h)
                r["full"][ci] = len(t.strip()) >= max(1, len(t) - 2)
        if not rows or not widths:
            return ""
        # Alignment, read back from the padding of each row's first line: _pad_cell puts the
        # spaces left (right-aligned), on both sides (centred) or right (left-aligned).
        aligns = []
        for ci in range(len(widths)):
            votes = {"left": 0, "right": 0, "center": 0}
            for r in rows:
                if ci >= len(r["texts"]):
                    continue
                t = r["texts"][ci][1:-1] if len(r["texts"][ci]) >= 2 else r["texts"][ci]
                if not t.strip() or len(t.strip()) == len(t):
                    continue
                lead, trail = len(t) - len(t.lstrip()), len(t) - len(t.rstrip())
                votes["right" if lead and not trail else "center" if lead and trail
                      else "left"] += 1
            aligns.append(max(votes, key=lambda k: (votes[k], k == "left")))

        def tr(r: dict) -> str:
            el = "th" if r["hdr"] else "td"
            return "<tr>%s</tr>" % "".join(
                # v1.2.165: a row can have MORE cells than the first (a literal "\u2502" in a cell
                # splits it); aligns[ci] raised IndexError and froze the chat's view.
                '<%s%s>%s</%s>' % (el, "" if (aligns[ci] if ci < len(aligns) else "left") == "left"
                                   else ' style="text-align:%s"' % aligns[ci],
                                   "".join(c), el)
                for ci, c in enumerate(r["cells"]))
        head = "".join(tr(r) for r in rows if r["hdr"])
        body = "".join(tr(r) for r in rows if not r["hdr"])
        return ('<div class="mdtable-wrap"><table class="mdtable">%s%s</table></div>'
                % ("<thead>%s</thead>" % head if head else "",
                   "<tbody>%s</tbody>" % body if body else ""))

    def _line_html(self, ln: dict, raw: bool = False,
                   embeds: Optional[Dict[str, Any]] = None) -> str:
        parts: List[str] = []
        plain = bool(self._clickable_tag(ln))

        def piece(text: str, tags: Tuple[str, ...]) -> str:
            if not raw:
                return self._inline(text, tags, plain)
            if "code_block" in tags:
                return _linkify(text, _CODE_LINK)
            # A table. A long address is broken across lines there, so only the tag knows all of it.
            href = _tag_href(tags)
            s = html.escape(text)
            return _anchor(href, s, self._styles.get("link", "")) if href else s
        for sp in ln["spans"]:
            if "\x00" in sp["text"]:
                # embedded object: an image thumbnail becomes <img>, a code button
                # becomes a real button, anything else is a placeholder span.
                for chunk in re.split(r"(\x00)", sp["text"]):
                    if chunk == "\x00":
                        parts.append(self._embed_html(sp["tags"], embeds or {}))
                    elif chunk:
                        parts.append(piece(chunk, sp["tags"]))
                continue
            parts.append(piece(sp["text"], sp["tags"]))
        return "".join(parts)

    @staticmethod
    def _embed_html(tags: Tuple[str, ...], embeds: Dict[str, Any]) -> str:
        rec = next((embeds[t] for t in tags if t in embeds), None)
        if rec is None:
            return '<span class="embed"></span>'
        obj = getattr(rec, "obj", None)
        # v1.2.165: raster images only, and escaped - an svg data URI can carry script, and the
        # value was interpolated into src="..." as is.
        if isinstance(obj, str) and re.match(r"data:image/(png|jpe?g|gif|webp|bmp);", obj):
            # alt text keeps the image discoverable to a screen reader and to
            # find-in-page, neither of which a bare <img> gets.
            # C15: data-full carries a HANDLE for the ORIGINAL, because `obj` is a downscaled
            # thumbnail - the renderer cannot show more pixels than the URI holds. It is a file path
            # when there is one, or an "img:..." token when the image arrived inline (a composer
            # attachment has no file behind it). Empty only when neither exists, which is the honest
            # "zoom is all we have" case. Escaped: a Windows path is full of backslashes and can
            # hold quotes.
            full = html.escape(str((getattr(rec, "props", {}) or {}).get("path", "") or ""),
                               quote=True)
            return ('<img class="thumb" src="%s" data-link="1" data-full="%s" '
                    'alt="embedded image">' % (html.escape(obj, quote=True), full))
        text = str((getattr(rec, "props", {}) or {}).get("text", ""))
        if text:
            return '<button class="embedbtn" data-embed="1">%s</button>' % html.escape(
                text)
        return '<span class="embed"></span>'

    # ── stylesheet ────────────────────────────────────────────────────────
    def stylesheet(self) -> str:
        """CSS derived from the app's own tag table (see module docstring)."""
        rows = []
        for name, css in sorted(self._boot_styles.items()):
            rows.append(".%s{%s}" % (name, css))
        # C9 token colours are STATIC (one table for every code block, both themes), so they belong
        # here alongside the boot table rather than being re-derived per render.
        tok = _token_css()
        if tok:
            rows.append(tok)
        rows.append(_light_theme_css(self._boot_styles))
        return "\n".join(rows)


# v1.2.161: the tag table's colours were chosen for the dark theme, and the renderer writes them
# into the HTML as they are (inline on every span, and in the boot class rules). In the light theme
# that left reply text #E6E9EF on a near-white page - effectively invisible. The HTML is left alone
# (one renderer, two sinks, and the colour suite reads those exact hues); instead the light theme
# re-maps each dark hue to the matching light-theme variable, by class AND by inline value, so a
# drawer tag minted mid-turn (inline colour only) is covered too.
LIGHT_REMAP = {
    "#E6E9EF": "var(--text)", "#F9FAFB": "var(--text)", "#F3F4F6": "var(--text)",
    "#D1D5DB": "var(--text)", "#9AA3B2": "var(--dim)", "#333947": "var(--border)",
    "#60A5FA": "var(--accent)", "#3B82F6": "var(--accent)", "#7DD3FC": "#0E7490",
    "#22C55E": "var(--success)", "#F59E0B": "var(--warning)", "#D29922": "var(--warning)",
    "#EF4444": "var(--danger)",
}


def _light_theme_css(boot_styles: Dict[str, str]) -> str:
    """Light-theme overrides for the dark-theme hues in the tag table (see LIGHT_REMAP)."""
    pre = 'html[data-theme="light"] .transcript '
    rows = ["/* v1.2.161: light theme re-maps the tag table's dark-theme hues. */"]
    for name, decl in sorted(boot_styles.items()):
        m = re.search(r"(?:^|;)color:(#[0-9A-Fa-f]{3,8})", decl)
        if m and m.group(1).upper() in LIGHT_REMAP:
            rows.append("%s.%s{color:%s}" % (pre, name, LIGHT_REMAP[m.group(1).upper()]))
    for hexv, var in LIGHT_REMAP.items():
        # ';color:' / leading 'color:' only, so a background-color of the same hue never matches.
        rows.append('%s[style^="color:%s" i],%s[style*=";color:%s" i]{color:%s !important}'
                    % (pre, hexv, pre, hexv, var))
    return "\n".join(rows)
