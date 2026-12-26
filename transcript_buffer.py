# -*- coding: utf-8 -*-
r"""TranscriptBuffer - a duck-typed stand-in for the tk.Text transcript widget.

WHY THIS EXISTS
The app renders its transcript by calling ~22 methods on ONE object, self.chat_text:
MarkdownStream, render_inline, the accordion machinery, _show_handoff, _render_welcome
and all 13 worker-visible render targets. Every one of them is widget-generic already -
they take `widget` or use `self.app.chat_text`, and never reach for a Tk root.

So instead of reimplementing the transcript renderer in JavaScript (about 2,000 lines of
new code that could silently disagree with the Tk version - and this project has already
shipped a silent divergence of exactly that kind, when the model list vanished during
the settings promotion), the web UI reuses the REAL renderer against this buffer, then
turns the buffer into HTML. One renderer, two backends.

THE INDEX MODEL (measured against real Tk, not remembered - see
dev_scripts/_tk_index.py, which is what pinned every rule below)
  * Tk keeps a PHANTOM trailing newline. Internal S = content + "\n", always.
      index("end")    -> offset len(S)      (one line PAST the last real line)
      index("end-1c") -> offset len(S) - 1  (the true end of content)
    The app depends on this: at deskpilot.py:13111 it refuses to trust a captured
    end-index for delete(), because it resolves one line early.
  * insert() clamps its position to the true end, so insert("end", x) and
    insert(index("end"), x) both append to content - measured, both gave 'abcX'.
  * delete() works in S-space, then the invariant is restored by re-appending "\n"
    if the phantom was removed. That reproduces all three measured cases:
      "abc"    delete(end-1c,end) -> "abc"
      "abc\n"  delete(end-1c,end) -> "abc"      (the real newline goes)
      "abc\ndef" delete(end-1c,end) -> "abc\ndef"
  * "+Nc" / "-Nc" count characters in S-space, newlines included: on "ab\ncd\nef",
    index("1.0+3c") == "2.0" and index("1.0+4c") == "2.1".
  * tag_ranges() returns a FLAT tuple of "line.col" strings and the ranges MOVE when
    text is inserted or deleted before them.
  * search() returns an index string, or "" on a miss.
  * window_create()/image_create() are invisible to get() - Tk renders them as zero
    characters of text. Modelled as a zero-width marker run, so index arithmetic over
    them differs from Tk by one char. Nothing in the app does arithmetic across an
    embedded object, and the deviation is asserted in the parity test rather than
    assumed.
"""
from typing import Any, Dict, List, Optional, Tuple
import re

# A run is [text, tuple_of_tag_names]. Runs tile S exactly, in order.
#
# Zero-width runs are allowed and are how embedded objects are represented; they must
# never be merged away, because their position carries meaning.


class _Embedded:
    """Marker for a window_create()/image_create() entry."""

    __slots__ = ("kind", "obj", "props")

    def __init__(self, kind: str, obj: Any, props: Dict[str, Any]):
        self.kind = kind          # "window" | "image"
        self.obj = obj
        self.props = props

    def __repr__(self) -> str:
        return "<%s %r>" % (self.kind, self.props.get("text", ""))


class TranscriptBuffer:
    """The subset of tk.Text the transcript renderer actually uses.

    Deliberately NOT a general Text implementation: it supports exactly the calls
    `grep 'chat_text\\.'` finds in deskpilot.py, with Tk's measured semantics. Anything
    else raises, because a silent no-op in a renderer is how wrong text ships.
    """

    # The renderer reads widget.app for the link/code-button hooks (render_inline does
    # getattr(widget, "app", None)), so it is a real attribute, not a fiction.
    def __init__(self, app: Any = None, width: int = 900):
        self.app = app
        self._runs: List[list] = [["\n", ()]]      # S == "\n" == empty buffer
        self._tag_cfg: Dict[str, dict] = {}
        self._tag_binds: Dict[Tuple[str, str], Any] = {}
        self._binds: Dict[str, list] = {}
        self._embedded: List[_Embedded] = []
        self._width = width
        self._cursor = ""
        self._state = {"stick_bottom": True}
        self._seen_end = False
        self._end = None

    # ── S-space helpers ───────────────────────────────────────────────────
    def _text(self) -> str:
        return "".join(r[0] for r in self._runs)

    def _s(self) -> str:
        """Tk's internal string: content plus the phantom trailing newline."""
        s = self._text()
        return s if s.endswith("\n") else s + "\n"

    def _tail(self) -> list:
        """Where the page ends: [the runs this is about, length of S, last line, where that line starts].

        Nearly everything is written at the end, and a chat is thousands of writes. So this is kept, and `_append` moves it
        along. Everything else makes new runs, and then it is counted again."""
        if self._end is None or self._end[0] is not self._runs:
            s = self._s()
            last = len(s) - 1
            self._end = [self._runs, len(s), s.count("\n", 0, last) + 1, s.rfind("\n", 0, last) + 1]
        return self._end

    def _append(self, text: str, tags: Tuple[str, ...]) -> bool:
        """Put text at the end, before the phantom newline, without going over the page. The runs come out as `insert` and
        `_norm_runs` would leave them."""
        end, runs = self._tail(), self._runs
        if not runs[-1][0].endswith("\n"):
            return False
        after = [runs.pop()]
        if after[0][0] == "\n":
            while runs and not runs[-1][0]:             # an embed can leave an empty run, and text goes before it
                after.insert(0, runs.pop())
        else:
            before, tag = after[0]
            after = [["\n", tag]]
            runs.append([before[:-1], tag])
        for r in [[text, tags]] + after:
            if runs and runs[-1][1] == r[1] and "\x00" not in runs[-1][0] and "\x00" not in r[0]:
                runs[-1][0] += r[0]
            else:
                runs.append(r)
        lines = text.count("\n")
        if lines:
            end[2] += lines
            end[3] = end[1] + text.rfind("\n")
        end[1] += len(text)
        return True

    def _norm_runs(self) -> None:
        """Guarantee the runs tile S, i.e. S always ends in exactly one newline."""
        s = self._text()
        if not s.endswith("\n"):
            self._runs.append(["\n", ()])
        # merge adjacent runs with identical tags, but never across an embedded marker
        out: List[list] = []
        for r in self._runs:
            if out and out[-1][1] == r[1] and "\x00" not in out[-1][0] \
                    and "\x00" not in r[0]:
                out[-1][0] += r[0]
            else:
                out.append([r[0], r[1]])
        self._runs = out

    @staticmethod
    def _linecol(off: int, s: str) -> str:
        line = s.count("\n", 0, off) + 1
        start = s.rfind("\n", 0, off) + 1
        return "%d.%d" % (line, off - start)

    @staticmethod
    def _offset(linecol: str, s: str) -> int:
        line, _, col = linecol.partition(".")
        if line == "":
            line, col = "1", "0"
        ln, cl = int(line), int(col or 0)
        if ln < 1:
            raise ValueError("Tk line numbers are 1-based: %r" % linecol)
        pos = 0
        for _ in range(ln - 1):
            nxt = s.find("\n", pos)
            if nxt < 0:
                # Tk clamps a beyond-the-end line to the last line's end.
                return len(s)
            pos = nxt + 1
        return min(pos + cl, len(s))

    # Tk index grammar: a base, then operators that may be ATTACHED ("end-1c",
    # "1.0+3c") or SPACE-SEPARATED ("1.0 lineend", "end-1c linestart"). The first
    # version of this split on whitespace only, so "end-1c" reached _offset() as a
    # line.col and raised ValueError - which is why this is tokenised properly.
    _IDX_TOK = re.compile(
        r"""(?P<num>[+-]\d+[aceglnp])      # attached  +3c / -1l
            |(?P<word>lineend|linestart|wordstart|wordend|right|left)
            |(?P<sp>[+-]\s*\d+\s*[aceglnp])  # spaced    + 3 c
            |(?P<base>sel\.\w+|end|insert|current|anchor|\d+\.\d*|\d+)
        """, re.X)

    def _off(self, spec: Any) -> int:
        """Resolve a Tk index spec to an offset in S."""
        if isinstance(spec, int):
            return max(0, min(int(spec), len(self._s())))
        _, size, line, start = self._tail()
        if spec == "end":
            return size
        if spec in ("end-1c", "%d.%d" % (line, size - 1 - start)):
            return size - 1
        s = self._s()
        toks = [m for m in self._IDX_TOK.finditer(str(spec).strip())]
        if not toks:
            raise ValueError("unparsable Tk index: %r" % spec)
        base = toks[0].group("base")
        if base is None:
            raise ValueError("index must start with a base: %r" % spec)
        if base == "end":
            off = len(s)
        elif base in ("insert", "current", "anchor"):
            off = len(s) - 1 if s.endswith("\n") else len(s)
        elif base.startswith("sel."):
            rng = self.tag_ranges("sel")
            off = self._offset(rng[0] if base == "sel.first" else rng[1], s) \
                if rng else 0
        else:
            off = self._offset(base, s)
        for m in toks[1:]:
            t = m.group("num") or (m.group("sp") or "").replace(" ", "")
            if t:
                sign, n, unit = t[0], int(t[1:-1]), t[-1]
                if unit == "c":
                    off += n if sign == "+" else -n
                elif unit == "l":
                    for _ in range(n):
                        if sign == "+":
                            nxt = s.find("\n", off)
                            off = len(s) if nxt < 0 else nxt + 1
                        else:
                            prv = s.rfind("\n", 0, off)
                            off = 0 if prv < 0 else prv
                elif unit == "p":
                    off += n if sign == "+" else -n
                else:                       # 'a' (chars) and 'g' (display chars)
                    off += n if sign == "+" else -n
                off = max(0, min(off, len(s)))
            else:
                w = m.group("word")
                if w is None and m.group("base") == "end":
                    # "2.end" is Tk shorthand for "2.lineend" - the base group matches
                    # the trailing 'end', so it must be read as a line-end operator, not
                    # dropped. Without this, delete("2.0","2.end") deletes nothing.
                    e = s.find("\n", off)
                    off = len(s) if e < 0 else e
                elif w == "linestart":
                    off = s.rfind("\n", 0, off) + 1
                elif w == "lineend":
                    e = s.find("\n", off)
                    off = len(s) if e < 0 else e
                elif w == "wordstart":
                    while off > 0 and s[off - 1] not in " \n\t":
                        off -= 1
                elif w == "wordend":
                    while off < len(s) and s[off] not in " \n\t":
                        off += 1
        return max(0, min(off, len(s)))

    # ── the mutating API ──────────────────────────────────────────────────
    def insert(self, index: Any, text: Any, tags: Any = None,
               **_ignore: Any) -> str:
        if isinstance(text, TranscriptBuffer) or text is None:
            text = "" if text is None else str(text)
        text = str(text)
        if isinstance(tags, str):
            tags = (tags,)
        tg = tuple(tags or ())
        if text and self._off(index) >= self._tail()[1] - 1 and self._append(text, tg):
            return self.index("end-1c")
        s = self._s()
        # insert() clamps to the TRUE end, never into the phantom line (measured).
        pos = min(self._off(index), len(s) - 1 if s.endswith("\n") else len(s))
        # rebuild: split the run at pos, splice, re-tag
        out: List[list] = []
        cur = 0
        done = False
        for r in self._runs:
            rt, rtag = r[0], r[1]
            end = cur + len(rt)
            if not done and pos <= end:
                cut = pos - cur
                if cut:
                    out.append([rt[:cut], rtag])
                if text:
                    out.append([text, tg])
                if rt[cut:]:
                    out.append([rt[cut:], rtag])
                done = True
            else:
                out.append([rt, rtag])
            cur = end
        if not done:
            if text:
                out.append([text, tg])
        self._runs = out
        self._shift(pos, len(text))
        self._norm_runs()
        return self._linecol(min(pos + len(text), len(self._s())), self._s())

    def delete(self, index1: Any, index2: Any = None) -> str:
        s = self._s()
        a = self._off(index1)
        b = a if index2 is None else self._off(index2)
        if b < a:
            a, b = b, a
        if a == b:
            return ""
        out: List[list] = []
        cur = 0
        gone_embed = False
        for r in self._runs:
            rt, rtag = r[0], r[1]
            end = cur + len(rt)
            if "\x00" in rt and a < end and b > cur and "\x00" in rt[max(0, a - cur):b - cur]:
                gone_embed = True
            keep_head = rt[:max(0, min(len(rt), a - cur))]
            keep_tail = rt[max(0, min(len(rt), b - cur)):] if b > cur else rt
            if b <= cur:
                out.append([rt, rtag])
            else:
                if keep_head:
                    out.append([keep_head, rtag])
                if keep_tail and a < end:
                    out.append([keep_tail, rtag])
            cur = end
        self._runs = out
        self._shift(a, -(b - a))
        self._norm_runs()
        if gone_embed:
            # v1.2.165: forget embeds whose marker was deleted. They were kept for the life of the
            # process - every thumbnail of every chat ever shown (a chat switch deletes 1.0-end).
            live = {t for r in self._runs for t in r[1] if str(t).startswith("__embedded_")}
            self._embedded = [e for e in self._embedded
                              if "__embedded_%d__" % id(e) in live]
        return ""

    def replace(self, index1: Any, index2: Any, text: Any,
                tags: Any = None) -> str:
        self.delete(index1, index2)
        return self.insert(index1, text, tags)

    # ── queries ───────────────────────────────────────────────────────────
    def index(self, spec: Any) -> str:
        if spec == "end-1c":
            _, size, line, start = self._tail()
            return "%d.%d" % (line, size - 1 - start)
        s = self._s()
        return self._linecol(self._off(spec), s)

    def compare(self, i1: Any, op: str, i2: Any) -> bool:
        a, b = self._off(i1), self._off(i2)
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b,
                "==": a == b, "eq": a == b, "ne": a != b}[op]

    def get(self, index1: Any = "1.0", index2: Any = "end-1c",
            sep: str = "") -> str:
        s = self._s()
        a, b = self._off(index1), self._off(index2)
        if b < a:
            a, b = b, a
        # embedded markers contribute no characters, exactly as Tk's get() omits them
        buf, cur = [], 0
        for r in self._runs:
            rt = r[0]
            end = cur + len(rt)
            if rt == "\x00":
                cur = end
                continue
            lo, hi = max(a, cur), min(b, end)
            if hi > lo:
                buf.append(rt[lo - cur: hi - cur])
            cur = end
        return "".join(buf)

    def search(self, pattern: Any, index1: Any, stop: Any = None,
               nocase: bool = False, **_kw: Any) -> Any:
        s = self._s()
        a = self._off(index1)
        b = self._off(stop) if stop is not None else len(s)
        hay = s[a:b]
        if nocase:
            i = hay.lower().find(str(pattern).lower())
        else:
            i = hay.find(str(pattern))
        if i < 0:
            return ""
        return self._linecol(a + i, s)

    def count(self, i1: Any, i2: Any, *units: Any) -> Tuple[int, ...]:
        a, b = sorted((self._off(i1), self._off(i2)))
        return (b - a,)

    def dlineinfo(self, index: Any) -> None:
        return None      # no geometry in a buffer; callers already handle None

    # ── tags ──────────────────────────────────────────────────────────────
    def tag_configure(self, tagName: str = None, cnf: Any = None,
                      **kw: Any) -> Any:
        if tagName is None:
            return dict(self._tag_cfg)
        if isinstance(cnf, str):
            # tag_configure(tag, "option") is Tk's QUERY form - it returns the value.
            if not kw:
                return self._tag_cfg.get(tagName, {}).get(cnf, "")
            self._tag_cfg.setdefault(tagName, {})[cnf] = kw["value"]
            return None
        if cnf is None and not kw:
            return dict(self._tag_cfg.get(tagName, {}))
        self._tag_cfg.setdefault(tagName, {}).update(cnf or {})
        self._tag_cfg[tagName].update(kw)
        return None

    tag_config = tag_configure

    def tag_names(self) -> Tuple[str, ...]:
        names = set(self._tag_cfg)
        for r in self._runs:
            names.update(r[1])
        return tuple(sorted(n for n in names if n))

    def _ranges(self, name: str) -> List[Tuple[int, int]]:
        out, cur, start = [], 0, None
        for r in self._runs:
            rt = r[0]
            end = cur + len(rt)
            if name in r[1]:
                if start is None:
                    start = cur
            else:
                if start is not None:
                    # end at CUR (the start of this untagged run), NOT at end: using
                    # `end` here made every range one whole run too long, which is what
                    # ate a line in the accordion test.
                    out.append((start, cur))
                    start = None
            cur = end
        if start is not None:
            out.append((start, cur))
        return out

    def tag_ranges(self, tagName: str) -> Tuple[str, ...]:
        s = self._s()
        out: List[str] = []
        for a, b in self._ranges(tagName):
            out.append(self._linecol(a, s))
            out.append(self._linecol(b, s))
        return tuple(out)

    def tag_add(self, tagName: str, index1: Any, index2: Any = None) -> None:
        a = self._off(index1)
        b = a + 1 if index2 is None else self._off(index2)
        if b < a:
            a, b = b, a
        out, cur = [], 0
        for r in self._runs:
            rt, rtag = r[0], r[1]
            end = cur + len(rt)
            if b <= cur or a >= end or name_in(rtag, tagName):
                out.append([rt, rtag])
            else:
                lo, hi = max(a, cur), min(b, end)
                if lo > cur:
                    out.append([rt[:lo - cur], rtag])
                out.append([rt[lo - cur: hi - cur], rtag + (tagName,)])
                if hi < end:
                    out.append([rt[hi - cur:], rtag])
            cur = end
        self._runs = out
        self._norm_runs()

    def tag_remove(self, tagName: str, index1: Any = "1.0",
                   index2: Any = "end") -> None:
        a = self._off(index1)
        b = self._off(index2)
        if b < a:
            a, b = b, a
        out, cur = [], 0
        for r in self._runs:
            rt, rtag = r[0], r[1]
            end = cur + len(rt)
            if name_in(rtag, tagName) and not (b <= cur or a >= end):
                lo, hi = max(a, cur), min(b, end)
                nt = tuple(x for x in rtag if x != tagName)
                if lo > cur:
                    out.append([rt[:lo - cur], rtag])
                out.append([rt[lo - cur: hi - cur], nt])
                if hi < end:
                    out.append([rt[hi - cur:], rtag])
            else:
                out.append([rt, rtag])
            cur = end
        self._runs = out
        self._norm_runs()

    def tag_delete(self, *names: str) -> None:
        for n in names:
            self._tag_cfg.pop(n, None)
            for k in [k for k in self._tag_binds if k[0] == n]:
                self._tag_binds.pop(k, None)
            for r in self._runs:
                if n in r[1]:
                    r[1] = tuple(x for x in r[1] if x != n)
        self._norm_runs()

    def tag_cget(self, tagName: str, opt: str) -> Any:
        return self._tag_cfg.get(tagName, {}).get(opt)

    def tag_bind(self, tagName: str, sequence: str, func=None,
                 add: Any = None) -> Any:
        if func is None:
            return self._tag_binds.get((tagName, sequence))
        self._tag_binds[(tagName, sequence)] = func
        return None

    def tag_has(self, tagName: str, index: Any) -> bool:
        p = self._off(index)
        return any(a <= p < b for a, b in self._ranges(tagName))

    # ── embedded objects ──────────────────────────────────────────────────
    def window_create(self, index: Any, window: Any = None, **kw: Any) -> None:
        self._embed("window", window, index, kw)

    def image_create(self, index: Any, image: Any = None, **kw: Any) -> None:
        self._embed("image", image, index, kw)

    def _embed(self, kind: str, obj: Any, index: Any, kw: Dict[str, Any]) -> None:
        rec = _Embedded(kind, obj, dict(kw))
        self._embedded.append(rec)
        # A zero-width marker run: invisible to get(), like Tk's, but it keeps its own
        # position and its own tag set so the HTML layer can find it again.
        self._marker(index, "\x00", ("__embedded_%d__" % id(rec),))
        self._last_embed = rec

    def _marker(self, index: Any, text: str, tags: Tuple[str, ...]) -> None:
        s = self._s()
        pos = min(self._off(index), len(s) - 1 if s.endswith("\n") else len(s))
        out, cur, done = [], 0, False
        for r in self._runs:
            rt, rtag = r[0], r[1]
            end = cur + len(rt)
            if not done and pos <= end:
                cut = pos - cur
                if cut:
                    out.append([rt[:cut], rtag])
                out.append([text, tags])
                out.append([rt[cut:], rtag])
                done = True
            else:
                out.append([rt, rtag])
            cur = end
        if not done:
            out.append([text, tags])
        self._runs = out
        self._shift(pos, len(text))
        self._norm_runs()

    # ── tag bookkeeping under insert/delete ───────────────────────────────
    def _shift(self, at: int, delta: int) -> None:
        """Ranges are stored implicitly in the runs, so nothing to shift: the runs
        themselves moved. Kept as a hook because Tk's behaviour here is the whole
        point of the parity test - if it ever needs explicit work, it goes here."""
        return None

    # ── widget-ish surface the renderer touches ───────────────────────────
    def bind(self, sequence: str = "", func=None, add: Any = None) -> Any:
        if func is None:
            return self._binds.get(sequence)
        self._binds.setdefault(sequence, [])
        if add:
            self._binds[sequence].append(func)
        else:
            self._binds[sequence] = [func]
        return None

    def bind_all(self, sequence: str = "", func=None, add: Any = None) -> Any:
        return None

    def configure(self, cnf: Optional[dict] = None, **kw: Any) -> None:
        if "cursor" in kw:
            self._cursor = kw["cursor"] or ""
        if "width" in kw:
            try:
                self._width = int(kw["width"])
            except Exception:
                pass
        for k, v in (cnf or {}).items():
            self.configure(**{k: v})

    config = configure

    def cget(self, key: str) -> Any:
        return {"cursor": self._cursor, "width": self._width}.get(key, "")

    def winfo_width(self) -> int:
        return self._width

    def winfo_reqwidth(self) -> int:
        return self._width

    def winfo_height(self) -> int:
        return 600

    def winfo_reqheight(self) -> int:
        return 600

    def winfo_children(self) -> list:
        return list(self._embedded)

    def winfo_exists(self) -> bool:
        return True

    def winfo_ismapped(self) -> bool:
        return True

    def yview(self, *args: Any) -> Tuple[float, float]:
        return (0.0, 1.0) if self._state.get("stick_bottom") else (0.0, 0.5)

    def yview_moveto(self, f: float) -> None:
        pass

    def yview_scroll(self, n: Any, what: str) -> None:
        pass

    def xview(self, *args: Any) -> Tuple[float, float]:
        return (0.0, 1.0)

    def see(self, index: Any) -> None:
        self._seen_end = True

    def mark_set(self, name: str, index: Any) -> None:
        pass

    def mark_gravity(self, name: str, direction: str = "") -> Any:
        return "right"

    def edit_modified(self, *a: Any) -> Any:
        return False

    def focus_set(self) -> None:
        pass

    def pack(self, **kw: Any) -> None:
        pass

    def grid(self, **kw: Any) -> None:
        pass

    def place(self, **kw: Any) -> None:
        pass

    def destroy(self) -> None:
        self._runs = [["\n", ()]]

    def edit_separator(self) -> None:
        """Tk's undo-group separator. The buffer keeps no undo stack, so this is a
        genuine no-op rather than a stub - but it must EXIST, because the input box's
        paste handler calls it and an AttributeError there would kill the paste."""
        return None

    # ── for the HTML layer and the tests ──────────────────────────────────
    def content(self) -> str:
        """What the user sees, phantom excluded - i.e. get('1.0','end-1c')."""
        return self.get("1.0", "end-1c")

    def runs(self) -> List[Tuple[str, Tuple[str, ...]]]:
        return [(r[0], r[1]) for r in self._runs]

    def embedded(self) -> List[_Embedded]:
        return list(self._embedded)

    def tag_map(self) -> Dict[str, dict]:
        return {k: dict(v) for k, v in self._tag_cfg.items()}

    def clear(self) -> None:
        self._runs = [["\n", ()]]
        self._embedded = []


# v1.2.161: a change counter, so the web pump can skip re-rendering an unchanged transcript.
# The pump used to render the WHOLE buffer to HTML 20 times a second just to compare the string
# with the last one - on a long chat that is the app's biggest idle cost. Every method that can
# change what render() produces bumps `version` AFTER it runs, so a render that raced a mutation
# is always followed by another one.
TranscriptBuffer.version = 0


def _bumps(fn):
    def wrapper(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        finally:
            self.version += 1
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    wrapper.__wrapped__ = fn
    return wrapper


for _name in ("insert", "delete", "replace", "tag_configure", "tag_add", "tag_remove",
              "tag_delete", "tag_bind", "window_create", "image_create", "destroy", "clear"):
    setattr(TranscriptBuffer, _name, _bumps(getattr(TranscriptBuffer, _name)))
del _name


def name_in(tags: Tuple[str, ...], name: str) -> bool:
    return name in tags
