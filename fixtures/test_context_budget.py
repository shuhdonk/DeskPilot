# -*- coding: utf-8 -*-
r"""Batch 2 (M1' request-segment snapshot, M2 live context display, M3 compaction char floor).

Same rule as batch 1: every helper is checked NEXT TO its wiring, because a function that exists
but is never called is decoration - the 2026-11-09 sidebar bug had a working setter and a green
gate. Here the wiring that matters most is the stamp inside the agentic loop: it sits inside
`try/except Exception: pass`, so a NameError in it is swallowed, the feature silently does nothing,
and a source-grep-only test still passes. So the stamp's inputs are checked against the real
module, not just against the text of the file.

The safety property this suite exists to protect: _ctx_used feeds the compaction and handoff
gates. A DISPLAY estimate must never be able to move it. Several checks assert exactly that.

Runs headless: no window, no server, no model.
"""
import io
import json
import os
import re
import sys
import pathlib
import tempfile
import threading

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


iso = pathlib.Path(tempfile.mkdtemp(prefix="b2_"))
os.environ["LOCALAPPDATA"] = str(iso)
import deskpilot as A
import tempfile as _tf                                           # noqa: E402
# Fixed at import, beside deskpilot.py: move it or the compaction checks write a chat file there.
A.CHATS_FILE = pathlib.Path(_tf.mkdtemp(prefix="dpstore_")) / "deskpilot_chats.json"

SRC = (HERE / "deskpilot.py").read_bytes().decode("utf-8")
SLINES = SRC.split("\r\n")

print("=== names exist (not vacuous) ===")
for fn in ("_ctx_segment_sizes", "fmt_ctx_used"):
    check("module: %s" % fn, hasattr(A, fn))
for m in ("_set_ctx_segments", "_ctx_display_used", "_set_ctx_used", "_update_ctx_usage_label",
          "_maybe_compact_context"):
    check("method: %s" % m, hasattr(A.DeskpilotApp, m))
check("COMPACTION_MIN_OLD_CHARS defined", hasattr(A, "COMPACTION_MIN_OLD_CHARS"))
check("constant is a positive int", isinstance(A.COMPACTION_MIN_OLD_CHARS, int)
      and A.COMPACTION_MIN_OLD_CHARS > 0, repr(getattr(A, "COMPACTION_MIN_OLD_CHARS", None)))

# ── M1' ─────────────────────────────────────────────────────────────────────────────────────
print("\n=== M1'  _ctx_segment_sizes arithmetic ===")
sysmsg = {"role": "system", "content": "S" * 400}              # ~100 tok by char/4
builtin = [{"type": "function", "function": {"name": "read_local_file",
                                             "description": "D" * 800}}]
mcpt = [{"type": "function", "function": {"name": "browser_click",
                                          "description": "M" * 400}}]
reqs = [{"role": "user", "content": "U" * 2000},
        {"role": "assistant", "content": "A" * 2000}]
segs = A._ctx_segment_sizes(sysmsg, builtin + mcpt, reqs, {"browser_click"})
check("returns a dict", isinstance(segs, dict), repr(type(segs)))
check("system segment present", segs.get("system", 0) > 0, str(segs))
check("tools counts ONLY the builtin", segs.get("tools", 0) > 0
      and segs.get("tools_count") == 1, str(segs))
check("mcp counted separately", segs.get("mcp", 0) > 0
      and segs.get("mcp_count") == 1, str(segs))
check("builtin != mcp size", segs.get("tools") != segs.get("mcp"), str(segs))
check("messages excludes the system msg", segs.get("messages", 0) > 0, str(segs))
check("total == sum of segments",
      segs.get("total") == (segs.get("system", 0) + segs.get("tools", 0)
                            + segs.get("mcp", 0) + segs.get("messages", 0)), str(segs))
check("at is NOT injected by the helper (the stamp owns it)", "at" not in segs, str(segs))

print("\n=== M1'  never raises on garbage (a broken snapshot must not cost a turn) ===")
for label, args in (
        ("all None", (None, None, None, None)),
        ("non-dict tools", (sysmsg, ["not a dict", 7, None], reqs, set())),
        ("tool missing function", (sysmsg, [{"type": "function"}], reqs, set())),
        ("non-dict messages", (sysmsg, builtin, ["x", 3, None], set())),
        ("mcp_names None", (sysmsg, builtin, reqs, None)),
        ("sysmsg not a dict", ("nope", builtin, reqs, set())),
):
    try:
        r = A._ctx_segment_sizes(*args)
        check("no raise: %s" % label, isinstance(r, dict), repr(type(r)))
    except Exception as e:
        check("no raise: %s" % label, False, "raised %r" % (e,))

# ── M2 ─────────────────────────────────────────────────────────────────────────────────────
print("\n=== M2  display estimate never moves a number that DECIDES ===")


class Fake:
    """Just enough of DeskpilotApp for the ctx display path. Deliberately NOT a real app: a
    real one needs Tk, and these methods touch no widgets except through the stub below."""
    _ctx_used = 0
    _ctx_est = 0
    _ctx_total = 100000
    _ctx_segments = {}
    label_calls = 0
    label_text = None

    def _update_ctx_usage_label(self):
        Fake.label_calls += 1

    _set_ctx_segments = A.DeskpilotApp._set_ctx_segments
    _ctx_display_used = A.DeskpilotApp._ctx_display_used
    _set_ctx_used = A.DeskpilotApp._set_ctx_used


f = Fake()
check("display starts at measured", f._ctx_display_used() == 0, str(f._ctx_display_used()))
f._set_ctx_used(5000)
check("_set_ctx_used still works", f._ctx_used == 5000, str(f._ctx_used))
check("display follows measured when est=0", f._ctx_display_used() == 5000,
      str(f._ctx_display_used()))
f._set_ctx_segments({"total": 9000, "system": 100, "tools": 200, "mcp": 50, "messages": 8650})
check("display takes the higher estimate", f._ctx_display_used() == 9000,
      str(f._ctx_display_used()))
check("THE SAFETY PROPERTY: _ctx_used untouched by the estimate", f._ctx_used == 5000,
      "estimate leaked into the value that gates compaction: %r" % f._ctx_used)
check("segments stored", f._ctx_segments.get("tools") == 200, str(f._ctx_segments))
check("label refreshed on set", Fake.label_calls > 0, str(Fake.label_calls))
f._set_ctx_segments({"total": 1000})
check("a LOW estimate never lowers the gauge", f._ctx_display_used() == 5000,
      str(f._ctx_display_used()))
# A junk snapshot must leave the LAST GOOD one on screen, not blank the tab.
_before = dict(f._ctx_segments)
f._set_ctx_segments(None)
check("None leaves the last good snapshot alone", f._ctx_segments == _before,
      str(f._ctx_segments))
f._set_ctx_segments({})
check("empty leaves the last good snapshot alone", f._ctx_segments == _before,
      str(f._ctx_segments))
check("and the estimate is not zeroed by junk", f._ctx_display_used() == 5000,
      str(f._ctx_display_used()))

print("\n=== M2  fmt_ctx_used marks an estimate ===")
# The SOURCE holds the escape text; the returned string holds the decoded glyph.
glyph = "\U0001F4CF"
base = A.fmt_ctx_used(98000, 159000)
approx = A.fmt_ctx_used(98000, 159000, approximate=True)
check("default is unmarked", glyph in base and "~" not in base, base)
check("approximate adds ~", glyph in approx and "~" in approx, approx)
check("only the marker differs", approx == base.replace(glyph + " ", glyph + " ~"),
      "%r vs %r" % (base, approx))
check("no-total branch marks too", "~" in A.fmt_ctx_used(98000, 0, approximate=True)
      and "~" not in A.fmt_ctx_used(98000, 0),
      A.fmt_ctx_used(98000, 0, approximate=True))
check("zero usage still returns ''", A.fmt_ctx_used(0, 159000, approximate=True) == "",
      repr(A.fmt_ctx_used(0, 159000, approximate=True)))
check("approximate is keyword-optional (old callers unaffected)",
      A.fmt_ctx_used(98000, 159000) == base, "signature broke positional callers")

# ── M3 ─────────────────────────────────────────────────────────────────────────────────────
print("\n=== M3  the char floor actually skips the summary call ===")
CALLS = {"n": 0}


class Compactor:
    """Fake self for _maybe_compact_context. Stubs exactly what the post-gate path touches, and
    counts summary calls so 'declined' is proven by absence of the round trip, not by a grep."""
    _closed = False

    def __init__(self, messages):
        self._stop_event = threading.Event()
        self.settings = {"compaction_threshold": 70, "compaction_keep_recent": 30}
        self.chats = {"chats": {"c1": {"messages": messages, "title": "t"}}}
        # A Dict[str, int] on the real app (deskpilot.py:10064), NOT a method - the first draft
        # of this fake gave it a function and the real code then did .get() on it.
        self._compaction_seq = {}

    def _generate_compaction_summary(self, old, chat):
        CALLS["n"] += 1
        return "SUMMARY"

    def _ctx_window(self):
        return 100000

    def _post(self, fn, *a, **k):
        try:
            fn(*a, **k)
        except Exception:
            pass

    _maybe_compact_context = A.DeskpilotApp._maybe_compact_context


def mk(n_old, old_len, n_recent=6, recent_len=40):
    msgs = [{"role": "user" if i % 2 == 0 else "assistant",
             "content": "x" * old_len} for i in range(n_old)]
    msgs += [{"role": "user" if i % 2 == 0 else "assistant",
              "content": "y" * recent_len} for i in range(n_recent)]
    return msgs


# 10 messages, keep_recent capped to 5 by COMPACTION_KEEP_MAX_FRACTION -> split=5 (>= MIN_OLD=4)
thin = mk(5, 20, 5, 20)          # 5 old one-liners: 100 chars total
c = Compactor(thin)
CALLS["n"] = 0
r = c._maybe_compact_context("c1", 90000, 100000, thin)
check("thin history: declines", r is False, repr(r))
check("thin history: NO summary call (the round trip is skipped)", CALLS["n"] == 0,
      "summary called %d time(s)" % CALLS["n"])
check("thin history: messages untouched", len(thin) == 10, str(len(thin)))

fat = mk(5, 2000, 5, 20)         # 5 old messages, 10,000 chars: worth folding
c = Compactor(fat)
CALLS["n"] = 0
r = c._maybe_compact_context("c1", 90000, 100000, fat)
check("fat history: compacts", r is True, repr(r))
check("fat history: summary called once", CALLS["n"] == 1, "called %d" % CALLS["n"])
check("fat history: list rebound in place", len(fat) < 10, str(len(fat)))

print("\n=== M3  the count floor still works (this adds, it does not replace) ===")
tiny = mk(2, 5000, 4, 20)        # 2 old fat messages: chars fine, COUNT too low
c = Compactor(tiny)
CALLS["n"] = 0
r = c._maybe_compact_context("c1", 90000, 100000, tiny)
check("too few old messages: declines", r is False, repr(r))
check("too few old messages: no summary call", CALLS["n"] == 0, str(CALLS["n"]))

print("\n=== M3  cannot strand a chat compaction could rescue ===")
# Below threshold, above threshold, off: every pre-existing early exit must still return False
# for its own reason, and none of them may be reached past the new gate.
for label, used, total, thr in (("below threshold", 1000, 100000, 70),
                                ("threshold off", 90000, 100000, 0),
                                ("no window", 90000, 0, 70),
                                ("no usage", 0, 100000, 70)):
    m = mk(5, 2000, 5, 20)
    c = Compactor(m)
    c.settings["compaction_threshold"] = thr
    CALLS["n"] = 0
    r = c._maybe_compact_context("c1", used, total, m)
    check("unchanged: %s -> False, no call" % label, r is False and CALLS["n"] == 0,
          "r=%r calls=%d" % (r, CALLS["n"]))

# ── wiring ──────────────────────────────────────────────────────────────────────────────────
print("\n=== WIRING: the loop actually calls this (the failure mode that keeps recurring) ===")
stamp_i = [i for i, l in enumerate(SLINES) if "_ctx_segment_sizes(_sysmsg" in l]
check("stamp present in the loop", len(stamp_i) == 1, "found %d" % len(stamp_i))
if stamp_i:
    i = stamp_i[0]
    win = "\n".join(SLINES[max(0, i - 20):i + 12])
    check("stamp posts to the main thread", "_set_ctx_segments" in win, win[-200:])
    check("stamp stamps a time", '"at"] = time.time()' in win or '["at"] = time.time()' in win)
    check("stamp is guarded", "except Exception" in win)
    # The names it reads must be bound ABOVE it in the same function, or the except swallows a
    # NameError and the feature does nothing forever.
    fn_start = max(k for k in range(i) if re.match(r"^    def \w+\(", SLINES[k]))
    above = "\n".join(SLINES[fn_start:i])
    for nm in ("_sysmsg", "enabled_tools", "_req_msgs"):
        check("stamp input bound in scope: %s" % nm,
              bool(re.search(r"\b%s\s*[:=]" % re.escape(nm), above)),
              "%s never assigned before the stamp" % nm)
    check("stamp runs every step, not gated to step 0",
          "step == 0" not in win and "if step" not in win, win[-160:])

lbl = [i for i, l in enumerate(SLINES) if "text = fmt_ctx_used(" in l]
check("label updater uses the display helper",
      len(lbl) >= 1 and any("_ctx_display_used()" in "\n".join(SLINES[max(0, i - 4):i + 1])
                            for i in lbl), str(lbl))
reset = [i for i, l in enumerate(SLINES)
         if l.strip() == "self._ctx_est = 0           # v1.2.50 M2: and no estimate of it either"]
check("chat open resets the estimate", len(reset) == 1, "found %d" % len(reset))
if reset:
    near = "\n".join(SLINES[reset[0] - 3:reset[0] + 4])
    check("reset also clears the segments", "_ctx_segments = {}" in near, near[-200:])
    check("reset sits next to the _ctx_used reset", "_ctx_used = 0" in near, near[-200:])

print("\n=== WIRING: the estimate cannot reach a decision site ===")
# _ctx_est / _ctx_segments must appear ONLY in display code. If either shows up in a comparison
# that gates compaction/handoff, this batch has moved a threshold by accident.
bad = []
for i, l in enumerate(SLINES):
    if "_ctx_est" not in l and "_ctx_segments" not in l:
        continue
    s = l.strip()
    if s.startswith("#") or s.startswith('"""'):
        continue
    if re.search(r"(used|total)\s*[<>=!]+\s*.*_ctx_est", s) or \
       re.search(r"_ctx_est.*[<>]\s*(threshold|total)", s):
        bad.append("%d: %s" % (i + 1, s[:110]))
check("no gate compares against the estimate", not bad, "\n  ".join(bad))
check("compaction/handoff still read _ctx_used_run",
      SRC.count("_ctx_used_run") >= 3, str(SRC.count("_ctx_used_run")))

print("\n=== S1 deliberately NOT built (a guard against re-litigating it) ===")
# What S1 would have done: make the SYSTEM PROMPT vary with which tools are enabled. The thing to
# forbid is that coupling, NOT the pre-existing `if _keep` tool filter - that filter is the reason
# S1 was unnecessary (disabled schemas are already not sent). So the check is about the prompt
# builder's inputs, not about whether _keep exists.
bsm = re.search(r"def build_system_message\(([^)]*)\)", SRC)
check("build_system_message takes no tool/permission argument",
      bsm is not None and not re.search(r"tool|perm|enabled", bsm.group(1), re.I),
      bsm.group(1) if bsm else "(not found)")
check("no call passes the enabled set into the prompt builder",
      not re.search(r"build_system_message\([^)]*(enabled_tools|enabled_set|tool_names)", SRC),
      "a prompt that varies by enabled set busts the KV prefix cache - see SOW batch 2")
check("the prompt is built unconditionally on the request path",
      bool(re.search(r"_sysmsg\s*=\s*build_system_message\(", SRC)),
      "the real call is the module-level build_system_message, not self.")

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
