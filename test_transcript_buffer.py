# -*- coding: utf-8 -*-
r"""Differential test: TranscriptBuffer vs a REAL tk.Text, operation by operation.

This is the load-bearing test for the whole web port. The plan is to reuse the app's
existing transcript renderer against a non-Tk buffer, then emit HTML. If the buffer
disagrees with Tk anywhere, the web transcript is subtly wrong - wrong text deleted, a
collapsed drawer that eats the following paragraph - and it fails SILENTLY, because
nothing raises.

So: run an identical scripted sequence against both, and compare content, index(),
tag_ranges(), get() and compare() after EVERY step. Not spot checks - every step, because
the first divergence is the interesting one and a summary at the end hides it.

A withdrawn toplevel is enough for Tk to create the widget; nothing is mapped, so no
window appears on screen.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
from transcript_buffer import TranscriptBuffer

PASS = FAIL = 0
divergences = []


def check(name, a, b, note=""):
    global PASS, FAIL
    if a == b:
        PASS += 1
        return True
    FAIL += 1
    divergences.append("%s\n      tk=%r\n      buf=%r\n      %s"
                       % (name, a, b, note))
    print("FAIL  %s\n      tk=%r\n      buf=%r" % (name, a, b))
    return False


root = tk.Tk()
root.withdraw()
real = tk.Text(root)


def both(fn):
    """Run fn(widget) against Tk and the buffer, returning both results."""
    real.delete("1.0", "end")
    buf = TranscriptBuffer()
    return fn(real), fn(buf)


# ── scripted sequences ─────────────────────────────────────────────────────
# Each scenario is a list of (label, op) where op(widget) mutates it. After every op we
# snapshot everything observable and compare.
def snapshot(w):
    try:
        return {
            "content": w.get("1.0", "end-1c"),
            "end": w.index("end"),
            "end-1c": w.index("end-1c"),
            "1.0": w.index("1.0"),
            "cmp_end_lt_endm1c": bool(w.compare("end", "<", "end-1c")),
            "cmp_10_lt_end": bool(w.compare("1.0", "<", "end")),
        }
    except tk.TclError as e:                       # pragma: no cover
        return {"tclerror": str(e)}


def snapshot_buf(b):
    return {
        "content": b.get("1.0", "end-1c"),
        "end": b.index("end"),
        "end-1c": b.index("end-1c"),
        "1.0": b.index("1.0"),
        "cmp_end_lt_endm1c": bool(b.compare("end", "<", "end-1c")),
        "cmp_10_lt_end": bool(b.compare("1.0", "<", "end")),
    }


def run(name, ops, tags_to_watch=()):
    """Apply ops to both, comparing the full snapshot after each one."""
    real.delete("1.0", "end")
    buf = TranscriptBuffer()
    for i, (label, op) in enumerate(ops):
        try:
            op(real)
            rerr = None
        except Exception as e:
            rerr = type(e).__name__
        try:
            op(buf)
            berr = None
        except Exception as e:
            berr = type(e).__name__
        if rerr != berr:
            check("%s/%s raises alike" % (name, label), rerr, berr)
            continue
        check("%s/%s snapshot" % (name, label), snapshot(real), snapshot_buf(buf),
              "after %s" % label)
        for t in tags_to_watch:
            try:
                rr = tuple(str(x) for x in real.tag_ranges(t))
            except Exception:
                rr = ()
            check("%s/%s tag_ranges(%s)" % (name, label, t), rr, buf.tag_ranges(t))


print("=== 1. the app's own insert patterns ===")
run("insert", [
    ("plain", lambda w: w.insert("end", "abc")),
    ("newline", lambda w: w.insert("end", "\n")),
    ("tagged", lambda w: w.insert("end", "WORLD", ["hl", "body"])),
    ("more", lambda w: w.insert("end", " tail")),
    ("empty", lambda w: w.insert("end", "")),
    ("at-end-1c", lambda w: w.insert("end-1c", "<")),
    ("at-1.0", lambda w: w.insert("1.0", "PRE")),
], tags_to_watch=("hl",))

print("=== 2. the accordion dance (the real reason this exists) ===")
# _ui_tool_output_start: insert, capture tag_ranges, later delete that range and
# re-insert. If index resolution is off by the phantom newline this eats a line.
def accordion(w):
    w.insert("end", "header line\n")
    w.insert("end", "Running...\n", ["acc_1_body", "code_block"])
    r = w.tag_ranges("acc_1_body")
    w._cap = (str(r[0]), str(r[1]))
    return None


def accordion_finish(w):
    a, b = w._cap
    w.delete(a, b)
    w.insert(a, "done\n", ["acc_1_body"])
    return None


run("accordion", [
    ("start", accordion),
    ("finish", accordion_finish),
    ("recap", lambda w: None),
], tags_to_watch=("acc_1_body",))

print("=== 3. delete forms the app uses ===")
for label, seed, op in [
    ("delete 1.0 end", "abc\ndef\n", lambda w: w.delete("1.0", "end")),
    ("delete end-1c end", "abc", lambda w: w.delete("end-1c", "end")),
    ("delete end-1c end (nl)", "abc\n", lambda w: w.delete("end-1c", "end")),
    ("delete end-1c end (2nl)", "abc\n\n", lambda w: w.delete("end-1c", "end")),
    ("delete 2.0 2.end", "l1\nl2\nl3\n", lambda w: w.delete("2.0", "2.end")),
    ("delete same", "abc", lambda w: w.delete("1.0", "1.0")),
]:
    def mk(o=op, s=seed):
        def f(w):
            w.delete("1.0", "end")
            w.insert("end", s)
            o(w)
        return f
    real.delete("1.0", "end"); buf = TranscriptBuffer()
    real.insert("end", seed); buf.insert("end", seed)   # seed FIRST - an unseeded
    op(real); op(buf)                                    # delete proves nothing
    check("delete: %s" % label, real.get("1.0", "end-1c"), buf.content())
    check("delete: %s (index end)" % label, str(real.index("end")), buf.index("end"))

print("=== 4. index arithmetic across newlines ===")
real.delete("1.0", "end"); buf = TranscriptBuffer()
for w in (real, buf):
    w.insert("end", "ab\ncd\nef")
for spec in ("1.0", "end", "end-1c", "1.0+3c", "1.0+4c", "2.0+1c", "end-2c",
             "1.0 lineend", "2.0 linestart", "2.0 lineend", "3.0 lineend"):
    check("index(%s)" % spec, str(real.index(spec)), buf.index(spec))

print("=== 5. search + get + compare ===")
real.delete("1.0", "end"); buf = TranscriptBuffer()
for w in (real, buf):
    w.insert("end", "one\n\ntwo\n\nthree")
for pat, a, s in (("\n\n", "1.0", "end"), ("two", "1.0", "end"),
                  ("zzz", "1.0", "end"), ("\n", "2.0", "end")):
    check("search(%r,%s,%s)" % (pat, a, s), str(real.search(pat, a, s, nocase=True)),
          buf.search(pat, a, s, nocase=True))
check("get(1.0,end-1c)", real.get("1.0", "end-1c"), buf.get("1.0", "end-1c"))
check("get(2.0,3.0)", real.get("2.0", "3.0"), buf.get("2.0", "3.0"))
for i1, op, i2 in (("1.0", "<", "end"), ("end", "<", "end-1c"),
                   ("2.0", ">", "1.0"), ("end-1c", "==", "end-1c")):
    check("compare(%s %s %s)" % (i1, op, i2), bool(real.compare(i1, op, i2)),
          bool(buf.compare(i1, op, i2)))

print("=== 6. tag_add / tag_remove / tag_delete on a live range ===")
real.delete("1.0", "end"); buf = TranscriptBuffer()
for w in (real, buf):
    w.insert("end", "aaaa\nbbbb\ncccc")
for w in (real, buf):
    w.tag_add("mk", "2.0", "2.end")
check("tag_add ranges", tuple(str(x) for x in real.tag_ranges("mk")), buf.tag_ranges("mk"))
for w in (real, buf):
    w.insert("1.0", "XX")
check("tag_add ranges after prepend", tuple(str(x) for x in real.tag_ranges("mk")),
      buf.tag_ranges("mk"))
for w in (real, buf):
    w.tag_remove("mk", "1.0", "1.5")
check("tag_remove ranges", tuple(str(x) for x in real.tag_ranges("mk")),
      buf.tag_ranges("mk"))
for w in (real, buf):
    w.tag_delete("mk")
check("tag_delete ranges", tuple(str(x) for x in real.tag_ranges("mk")),
      buf.tag_ranges("mk"))

print("=== 7. elide semantics: what the collapsed drawer depends on ===")
# Tk elide hides text but keeps it in the buffer; get() still returns it. The HTML
# layer must reproduce "hidden but present", so confirm that is really the contract.
real.delete("1.0", "end"); buf = TranscriptBuffer()
for w in (real, buf):
    w.insert("end", "visible\n")
    w.insert("end", "HIDDEN\n", ["drawer_body"])
    w.tag_configure("drawer_body", elide=True)
check("elide keeps text in get()", real.get("1.0", "end-1c"), buf.content())
check("elide flag stored", bool(real.tag_configure("drawer_body", "elide")),
      bool(buf.tag_configure("drawer_body", "elide")))

print("=== 8. window_create invisibility (documented deviation) ===")
real.delete("1.0", "end"); buf = TranscriptBuffer()
btn = tk.Button(real, text="Copy Code")
real.insert("end", "code\n")
real.window_create(real.index("end-1c"), window=btn)
real.insert("end", "\n")
buf.insert("end", "code\n")
buf.window_create(buf.index("end-1c"), window=btn)
buf.insert("end", "\n")
check("window_create invisible to get()", real.get("1.0", "end-1c"), buf.content())
check("window_create leaves index('end') consistent", str(real.index("end")),
      buf.index("end"))
btn.destroy()

print("\n=== 9. control: the HARNESS can see a divergence ===")
# This harness's check() compares two VALUES (name, a, b) - it is not a boolean assert.
# The first version of this section passed (bool, message) and so compared True to a
# string, which failed for the wrong reason. A control that fails by accident proves
# nothing either way, so the arity is spelled out explicitly here.
_f0, _p0 = FAIL, PASS
check("(deliberate) this one MUST fail", "abc", "xyz", "expected failure")
moved_fail, moved_pass = FAIL - _f0, PASS - _p0
check("control: check() records a mismatch it is given", moved_fail, 1,
      "FAIL moved by %d" % moved_fail)
check("control: a failing check does not also count as a pass", moved_pass, 0,
      "PASS moved by %d" % moved_pass)
# Roll the deliberate failure back so the summary reflects the buffer, not the control.
FAIL -= 1
divergences[:] = [d for d in divergences if "expected failure" not in d]
check("control: rollback leaves the tally honest", FAIL, _f0)

root.destroy()

print("\n=== SUMMARY ===")
print("%d passed, %d failed" % (PASS, FAIL))
if divergences:
    print("\n--- first divergences ---")
    for d in divergences[:12]:
        print("  " + d)
sys.exit(1 if FAIL else 0)
