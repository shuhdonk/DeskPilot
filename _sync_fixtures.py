# -*- coding: utf-8 -*-
r"""Copy the verification fixtures into fixtures/ so the gate's backup check can pass.

Needed because the gate checks that fixtures/ MATCHES the working tree (a stale backup protects
nothing), so any edit to a fixture must be followed by a sync. Doing it by hand is how drift
starts; this is the one command.

  py -3 _sync_fixtures.py          copy anything that differs
  py -3 _sync_fixtures.py --check  report drift, copy nothing (exit 1 if drifted)

The list of names lives in _gate.py (FIXTURE_NAMES) and is read from there, so this tool and the
gate can never disagree about what counts as a fixture.
"""
import io, sys, re, shutil, pathlib, hashlib
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
FIX = HERE / "fixtures"
gate = (HERE / "_gate.py").read_text(encoding="utf-8", errors="replace")

# ⚠ This used to be re.search(r"FIXTURE_NAMES\s*=\s*\(([^)]*)\)", ...). `[^)]*` stops at the FIRST
# closing paren, and the entries have explanatory comments between them, so a comment containing
# ")" silently truncated the list - fixtures after that point were never synced and the gate still
# passed, because it reads the real tuple. It bit three separate times (2026-11-12, 11-13, 11-13),
# each time costing a confusing "fixtures drifted" or a silently unprotected file.
#
# Read the tuple with ast.parse - the PRIMARY source, not a cross-check.
#
# Two alternatives failed, both measured rather than predicted:
#   * the original re.search(r"FIXTURE_NAMES\s*=\s*\(([^)]*)\)") stopped at the first `)`, so a
#     comment containing a paren silently truncated the list. It bit three separate times.
#   * a hand-rolled paren scanner written to fix that returned 34 of 68 names because it anchored
#     on the wrong `(`. Reaching for a parser when the language ships one is the actual mistake.
#
# ⚠ Also NOT by importing _gate: both files do `sys.stdout = io.TextIOWrapper(sys.stdout.buffer,
# ...)` at module level, so importing one from the other lets the discarded wrapper be garbage-
# collected, and deallocating a TextIOWrapper closes the buffer it wraps - the SAME buffer, so
# stdout dies mid-run with "I/O operation on closed file". Confirmed by a real crash, not
# theorised. ast.parse has no side effects at all.
import ast

_tree = ast.parse(gate)
_assign = next((n for n in ast.walk(_tree)
                if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == "FIXTURE_NAMES" for t in n.targets)), None)
if _assign is None:
    print("ABORT: could not read FIXTURE_NAMES out of _gate.py (no assignment found)")
    sys.exit(2)
names = [e.value for e in _assign.value.elts
         if isinstance(e, ast.Constant) and isinstance(e.value, str)]
if not names:
    print("ABORT: FIXTURE_NAMES parsed empty - the gate's own list is unreadable")
    sys.exit(2)
# A non-string element (a bare name, a stray comment-only line) would otherwise be dropped in
# silence, and an under-protected fixture is exactly the failure this file exists to prevent.
if len(names) != len(_assign.value.elts):
    print("ABORT: FIXTURE_NAMES has %d elements but only %d are plain strings"
          % (len(_assign.value.elts), len(names)))
    sys.exit(2)
if len(set(names)) != len(names):
    dupes = sorted({n for n in names if names.count(n) > 1})
    print("ABORT: FIXTURE_NAMES lists %s twice" % ", ".join(dupes))
    sys.exit(2)
print("FIXTURE_NAMES from _gate.py: %d entries" % len(names))

check_only = "--check" in sys.argv
FIX.mkdir(exist_ok=True)


def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()[:12]


copied, same, absent, extra = [], [], [], []
for n in names:
    src, dst = HERE / n, FIX / n
    if not src.is_file():
        absent.append(n)
        continue
    if dst.is_file() and sha(src) == sha(dst):
        same.append(n)
        continue
    if check_only:
        copied.append(n)
        continue
    shutil.copy2(str(src), str(dst))
    copied.append(n)

present = {p.name for p in FIX.iterdir()}
extra = sorted(present - set(names))

if check_only:
    print("%d identical, %d drifted, %d missing from the tree, %d not in the list"
          % (len(same), len(copied), len(absent), len(extra)))
    for n in copied:
        print("   DRIFT  %s" % n)
    for n in absent:
        print("   ABSENT %s" % n)
    for n in extra:
        print("   EXTRA  fixtures/%s (retired? delete it or add it to FIXTURE_NAMES)" % n)
    sys.exit(1 if (copied or absent) else 0)

print("copied %d, already identical %d" % (len(copied), len(same)))
for n in copied:
    print("   -> %s" % n)
if absent:
    print("not in the working tree (skipped): %s" % ", ".join(absent))
if extra:
    print("NOTE fixtures/ holds files no longer in FIXTURE_NAMES: %s" % ", ".join(extra))
print("fixtures/ now holds %d file(s)" % len(list(FIX.glob("*"))))
