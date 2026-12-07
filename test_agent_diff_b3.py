# -*- coding: utf-8 -*-
r"""Batch 3: report what the child changed, so the parent can apply it deliberately.

THE CLAIM THIS SUITE EXISTS TO PROTECT, in order of cost:

1. A DIFF THAT IS WRONG IS WORSE THAN NO DIFF. If the base text is not what the child
   started from, the hunk will "apply cleanly" and produce corruption. Section 5 changes
   the real file underneath a child and asserts the diff REFUSES to present a base it
   cannot vouch for, and flags the file as stale.

2. SILENCE IS A FINDING. A child that changed nothing must be reported as having changed
   nothing, not as a success - otherwise a failed edit reads as a completed task.
   Section 3 asserts this explicitly.

3. NEW AND DELETED FILES ARE CHANGES. A child that adds a module or removes one has
   changed the app; the parent must be told. Section 4 covers both.

4. THE MANIFEST IS THE BASE, NOT A RE-READ. The diff must compare against copy-time state,
   so an unchanged file never appears and a changed one shows only the real change.
"""
import io
import json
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

# Build a fake BASE_DIR so the diff has a real tree to compare against.
# NOTE: make_agent_workspace reads the module-global BASE_DIR at CALL time, so it must be
# patched before the workspace is created - patching afterwards leaves the real tree in place.
# ALSO: only names on AGENT_COPY_FILES / AGENT_COPY_GLOBS are copied, so the fixture must
# use a name that is actually on the list (deskpilot.py) rather than an arbitrary one.
tmp = pathlib.Path(tempfile.mkdtemp(prefix="b3diff_"))
APP_NAME = "deskpilot.py"
(tmp / APP_NAME).write_text("line one\nline two\nline three\n", encoding="utf-8")
(tmp / "web_main.py").write_text("untouched\n", encoding="utf-8")
(tmp / "test_sample.py").write_text("# a suite\n", encoding="utf-8")
app.BASE_DIR = tmp
app.agent_workspace_root = lambda: tmp / "_agents"

print("=== 1. a fresh workspace records a manifest ===")
ws = app.make_agent_workspace("run1")
check("workspace created", ws["error"] == "", ws["error"])
root = pathlib.Path(ws["path"])
man = root / app.AGENT_MANIFEST_NAME
check("the manifest exists", man.is_file())
data = json.loads(man.read_text(encoding="utf-8"))
check("it lists the copied files", APP_NAME in data and "web_main.py" in data,
      list(data)[:5])
check("it stores a hash per file", len(data[APP_NAME]) == 64, data.get(APP_NAME))

print("\n=== 2. an untouched workspace reports NO changes ===")
d = app.agent_workspace_diff(ws["path"])
check("no error", d["error"] == "", d["error"])
check("nothing changed", d["changed"] == [], d["changed"])
check("nothing added", d["added"] == [], d["added"])
check("nothing deleted", d["deleted"] == [], d["deleted"])
check("not stale", d["stale"] == [], d["stale"])

print("\n=== 3. a modified file is diffed against its copy-time text ===")
(root / APP_NAME).write_text("line one\nline TWO changed\nline three\n", encoding="utf-8")
d = app.agent_workspace_diff(ws["path"])
check("one file changed", len(d["changed"]) == 1, d["changed"])
rel, kind, body = d["changed"][0]
check("the right file", rel == APP_NAME, rel)
check("marked modified", kind == "modified", kind)
check("the diff shows the new line", "TWO changed" in body, body[:200])
check("the diff shows the old line removed", "-line two" in body, body[:200])
check("the unchanged file is absent",
      all(c[0] != "web_main.py" for c in d["changed"]))

print("\n=== 4. new and deleted files are reported as changes ===")
(root / "brand_new.py").write_text("print('hello')\n", encoding="utf-8")
(root / "web_main.py").unlink()
d = app.agent_workspace_diff(ws["path"])
check("the new file is in added", any(a[0] == "brand_new.py" for a in d["added"]),
      [a[0] for a in d["added"]])
check("its full content is included",
      "print('hello')" in [a[2] for a in d["added"] if a[0] == "brand_new.py"][0])
check("the deleted file is in deleted", "web_main.py" in d["deleted"], d["deleted"])

print("\n=== 5. a STALE base is refused, not guessed ===")
# Change the real file underneath the child, after the copy was taken.
(tmp / APP_NAME).write_text("COMPLETELY different now\n", encoding="utf-8")
d = app.agent_workspace_diff(ws["path"])
check("the changed file is flagged stale", APP_NAME in d["stale"], d["stale"])
entry = [c for c in d["changed"] if c[0] == APP_NAME]
check("it is still reported as changed", len(entry) == 1, entry)
check("but the base is marked unavailable",
      "base unavailable" in entry[0][1], entry[0][1])
check("and it says why rather than inventing a hunk",
      "changed since this copy was taken" in entry[0][2], entry[0][2][:200])
check("no bogus diff lines were produced", "-line two" not in entry[0][2])

print("\n=== 6. no manifest means no diff, and it says so ===")
# unlink, not rmtree: the manifest is a FILE, and rmtree on a file silently does nothing,
# which left the manifest in place and made this section pass a diff instead of an error.
(root / app.AGENT_MANIFEST_NAME).unlink()
d = app.agent_workspace_diff(ws["path"])
check("an error is reported", d["error"] != "", d)
check("and it mentions the manifest", "manifest" in d["error"].lower(), d["error"])

print("\n=== 7. a missing workspace is an error, not a crash ===")
d = app.agent_workspace_diff(str(tmp / "does_not_exist"))
check("no exception", d["error"] != "")
check("the message is useful", "no longer exists" in d["error"].lower()
      or "pruned" in d["error"].lower(), d["error"])
d = app.agent_workspace_diff("")
check("an empty path is refused", d["error"] != "")

print("\n=== 8. the diff budget is bounded ===")
ws2 = app.make_agent_workspace("run2")
root2 = pathlib.Path(ws2["path"])
big = "x" * 50000
for i in range(6):
    (root2 / ("big%d.py" % i)).write_text(big + str(i), encoding="utf-8")
d = app.agent_workspace_diff(ws2["path"])
total = sum(len(a[2]) for a in d["added"]) + sum(len(c[2]) for c in d["changed"])
check("the returned text is bounded", total <= app.AGENT_DIFF_MAX_CHARS + 4000,
      total)
check("and it says the budget was hit", bool(d["summary"]), d["summary"])

shutil.rmtree(str(tmp), ignore_errors=True)
print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
