# -*- coding: utf-8 -*-
r"""Batch 1: the per-child workspace.

THE CLAIM THIS SUITE EXISTS TO PROTECT, in order of cost:

1. THE MAIN TREE IS UNTOUCHABLE. A child works in a copy; nothing it does can reach the
   real modules. Section 5 hashes the real tree before and after and asserts no change.

2. THE COPY IS COMPLETE ENOUGH TO WORK IN. A child that gets a tree missing the fixtures
   or the suites will "test" its change against nothing and report a pass that means
   nothing. Section 3 asserts the load-bearing files are actually present.

3. THE COPY IS CHEAP. The whole shell is 115 MB; the pruned set must stay small or four
   concurrent children would churn half a gigabyte per round. Section 4 asserts the size
   ceiling, and asserts the ceiling FAILS when the list is widened - a guard that cannot
   fail is not a guard.

4. NO JUNK. _scratch, _archive, __pycache__, generated_images must never be copied: they
   are output, and copying them is how 14.9 MB becomes 115 MB.
"""
import hashlib
import io
import os
import pathlib
import shutil
import sys
import tempfile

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
        print("FAIL %s %s" % (name, str(extra)[:400]))


import deskpilot as app                                          # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp(prefix="b1ws_"))

# Point the workspace root at a temp dir so the test never writes into the real _agents/.
app.agent_workspace_root = lambda: tmp

print("=== 1. the copy list is explicit and small ===")
check("AGENT_COPY_FILES is a tuple of names", isinstance(app.AGENT_COPY_FILES, tuple))
check("it names the main modules",
      {"deskpilot.py", "web_main.py", "web_ui.html"} <= set(app.AGENT_COPY_FILES))
check("it does NOT glob everything", "*" not in app.AGENT_COPY_FILES)
check("a size ceiling exists", app.AGENT_COPY_MAX_MB > 0)
check("_scratch is not in the copy list", "_scratch" not in app.AGENT_COPY_DIRS)
check("_archive is not in the copy list", "_archive" not in app.AGENT_COPY_DIRS)
check("__pycache__ is not in the copy list", "__pycache__" not in app.AGENT_COPY_DIRS)

print("\n=== 2. a workspace is created and reported ===")
ws = app.make_agent_workspace("run_a")
check("no error", ws["error"] == "", ws["error"])
check("a path is returned", bool(ws["path"]))
check("the directory exists", pathlib.Path(ws["path"]).is_dir())
check("it counted files", ws["files"] > 0, ws["files"])
check("it measured a size", ws["mb"] > 0, ws["mb"])

root = pathlib.Path(ws["path"])

print("\n=== 3. the copy is complete enough to work in ===")
for name in ("deskpilot.py", "web_main.py", "web_ui.html"):
    check("%s copied" % name, (root / name).is_file())
check("fixtures/ copied", (root / "fixtures").is_dir())
check("at least one test suite copied",
      len(list(root.glob("test_*.py"))) > 0,
      len(list(root.glob("test_*.py"))))
check("the copied deskpilot.py is byte-identical to the real one",
      (root / "deskpilot.py").read_bytes() == (HERE / "deskpilot.py").read_bytes())

print("\n=== 4. the copy is cheap, and the ceiling can actually fail ===")
print("     measured: %d files, %.1f MB" % (ws["files"], ws["mb"]))
check("under the ceiling", ws["mb"] <= app.AGENT_COPY_MAX_MB, ws["mb"])
check("under 60 MB in practice", ws["mb"] < 60, ws["mb"])

# Prove the ceiling is load-bearing: with a 0.001 MB limit it must refuse and clean up.
old_max = app.AGENT_COPY_MAX_MB
app.AGENT_COPY_MAX_MB = 0.001
bad = app.make_agent_workspace("run_toobig")
app.AGENT_COPY_MAX_MB = old_max
check("an over-size copy is REFUSED", bad["error"] != "", bad)
check("and it says why", "ceiling" in bad["error"].lower(), bad["error"])
check("and it leaves nothing behind", not (tmp / "run_toobig").exists())

print("\n=== 5. the MAIN TREE is untouched by all of that ===")


def tree_hash(base):
    h = hashlib.sha256()
    for f in sorted(pathlib.Path(base).rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and "_agents" not in f.parts:
            h.update(str(f.relative_to(base)).encode())
            try:
                h.update(str(f.stat().st_size).encode())
            except OSError:
                pass
    return h.hexdigest()


before = tree_hash(HERE)
app.make_agent_workspace("run_b")
app.make_agent_workspace("run_c")
after = tree_hash(HERE)
check("creating workspaces did not change the real tree", before == after)

print("\n=== 6. no junk is copied ===")
for junk in ("_scratch", "_archive", "__pycache__", "generated_images", "_shots"):
    check("%s absent from the copy" % junk, not (root / junk).exists())

print("\n=== 7. a fresh run REPLACES a stale one of the same id ===")
marker = root / "MARKER.txt"
marker.write_text("left over from an earlier attempt", encoding="utf-8")
again = app.make_agent_workspace("run_a")
check("re-created without error", again["error"] == "", again["error"])
check("the stale marker is gone", not (root / "MARKER.txt").exists())

print("\n=== 8. pruning keeps the newest N and removes the rest ===")
for i in range(6):
    app.make_agent_workspace("keep_%d" % i)
before_n = len([d for d in tmp.iterdir() if d.is_dir()])
removed = app.prune_agent_workspaces(keep=2)
after_n = len([d for d in tmp.iterdir() if d.is_dir()])
check("prune reported removals", removed > 0, removed)
check("only 'keep' remained", after_n == 2, after_n)
check("it removed the right number", before_n - after_n == removed,
      (before_n, after_n, removed))
check("pruning again is a no-op", app.prune_agent_workspaces(keep=2) == 0)

print("\n=== 9. an unwritable root fails cleanly, it does not raise ===")
app.agent_workspace_root = lambda: pathlib.Path("Z:/definitely/not/here")
bad = app.make_agent_workspace("nope")
check("returns an error instead of raising", bad["error"] != "", bad)
check("and no path is claimed", bad["path"] == "")

shutil.rmtree(str(tmp), ignore_errors=True)
print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
