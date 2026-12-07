# -*- coding: utf-8 -*-
r"""One pass: verify every file this turn touched, and that no fact was LOST by the split.

The project's memory rule is "split, never delete" and "verify after splitting - every fact must
still be findable in the project". So this checks three things at once:
  1. budgets and index health (check_memory.py + raw char counts),
  2. the new/edited rows actually say what they should,
  3. the facts removed from the index row are still reachable in RULES.md / state-snapshots.md.
"""
import io, sys, re, subprocess, pathlib
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = pathlib.Path(r"C:\Users\ShuhDonk\Downloads\DeskPilot_Working_Directory")
D = ROOT / "projects" / "deskpilot"
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


mem = (D / "MEMORY.md").read_text(encoding="utf-8")
rules = (D / "RULES.md").read_text(encoding="utf-8")
snap = (D / "history" / "state-snapshots.md").read_text(encoding="utf-8")
sow = (D / "SCOPE_OF_WORK_quecto_features_2026-11-10.md").read_text(encoding="utf-8")
cmem = (D / "history" / "compaction-memory-quecto.md").read_text(encoding="utf-8")
defer = (D / "history" / "index-rows-deferred.md").read_text(encoding="utf-8")

print("=== 1. budgets ===")
check("MEMORY.md under 14,000", len(mem) <= 14000, "%d chars" % len(mem))
print("     MEMORY.md %d chars (%.1f%%)" % (len(mem), 100.0 * len(mem) / 14000))
r = subprocess.run([sys.executable, "check_memory.py"], cwd=str(ROOT), capture_output=True,
                   text=True, timeout=300, encoding="utf-8", errors="replace")
out = (r.stdout or "") + (r.stderr or "")
desk = [l for l in out.splitlines() if "deskpilot" in l.lower()]
print("     check_memory lines mentioning deskpilot:")
for l in desk[:8]:
    print("       ", l.strip()[:130])
check("check_memory reports no deskpilot FAIL",
      not any("FAIL" in l and "deskpilot:" in l for l in out.splitlines()),
      str(desk[:3])[:200])

print("\n=== 2. index rows say the right thing ===")
check("version rule is per-TURN", "per TURN" in mem and "One logical change = one number" not in mem)
check("git row points at RULES.md", "§Repo/git" in mem or "RULES.md" in mem.split("no `git` binary")[1][:400])
check("stale git measurements gone from index",
      "1,236,589" not in mem and "v1.2.32" not in mem and "46 `.pre-*`" not in mem)
# Was: `"owner APPROVED" in mem`. The approval is recorded verbatim in
# history/index-rows-deferred.md; it left the injected index when that file was split to fit its
# budget. Same class of staleness as the batch-count pin below: the pin demanded the fact sit in
# MEMORY.md specifically, which was never the invariant - reachability is.
check("Quecto approval recorded (index or deferred sibling)",
      "owner APPROVED" in mem or "owner APPROVED" in defer)
# Was: `"InContext" in mem`, labelled "mentions M1 keystone". Two things were wrong. The label
# named the RETRACTED M1 claim, and the M1 retraction is precisely why per-entry InContext/Visible
# flags are NOT needed here - so the check demanded a stale framing. The true fact (Quecto stores
# full history with per-entry flags; DeskPilot's compaction replaces the live list instead) lives
# in history/compaction-memory-quecto.md, so that is what gets asserted, against the right file.
check("Quecto compaction note records the InContext/Visible finding",
      "InContext" in cmem, "%d chars" % len(cmem))
# Was: rows starting with the old heading text. The read-first table now words that row
# "before working on the Quecto Harness feature port", so the prefix matched NOTHING and the count
# was 0 - a check asserting "exactly one" that finds zero passes vacuously in the direction that
# matters (deleting the row entirely would also pass). Pin the real invariant: exactly one row
# routes to the Quecto SOW.
check("only ONE Quecto routing row in the read-first table",
      len([l for l in mem.split(chr(10))
           if l.startswith("|") and "SCOPE_OF_WORK_quecto_features" in l]) == 1,
      "%d routing rows" % len([l for l in mem.split(chr(10))
                               if l.startswith("|") and "SCOPE_OF_WORK_quecto_features" in l]))
# Same collapse as _sow_verify.py: assert the fact is reachable, not the old heading.
check("tail row still present (was past the cliff)", "unlisted files" in mem.lower() and "memory-layout-and-open-items.md" in mem)

print("\n=== 3. facts removed from the index are still reachable ===")
for label, needle, where in (
        ("repo copy is byte-identical (CRLF claim false)", "byte-identical", rules),
        ("core.autocrlf unset", "autocrlf", rules),
        ("old-machine paths listed", "Shuhdonk\\DeskPilot", rules),
        ("off-disk backup rule", "off-disk backup", rules),
        ("refs read without git", "plain text", rules),
        ("measured repo state in snapshot", "ee30004", snap),
        ("v1.1.92 is what main points at", "v1.1.92", snap),
        (".pre-* count measured", "43", snap),
        ("repo file size measured", "1,269,931", snap)):
    check("%s -> in %s" % (label, "RULES" if where is rules else "snapshot"), needle in where)

print("\n=== 4. SOW content ===")
for need in ("M1", "InContext", "compactFloor", "Compacts in", "Binary, not compared",
             "pygments", "single-slot", "Revert", "PROJECTS", "MIT"):
    check("SOW mentions %s" % need, need in sow)
_L = sow.split("\n")
_bs = next(i for i, l in enumerate(_L) if l.startswith("## 5. Batches"))
_be = next(i for i, l in enumerate(_L) if l.startswith("## 6."))
_blob = "\n".join(_L[_bs:_be])
# Counted inside the batch table only: the §8 gap tables reuse the same `| **N** |` row shape, so
# counting the whole document reported 17 and could never have noticed a batch going missing.
_nb = len(re.findall(r"^\| \*\*\d+\*\* \|", _blob, re.M))
check("SOW has batches 0-11 in the batch table",
      _nb == 12 and all(re.search(r"^\| \*\*%d\*\* \|" % i, _blob, re.M) for i in range(12)),
      "found %d" % _nb)
check("SOW has a decisions section", "## 7. Decisions" in sow,
      "the heading was renamed from 'Open decisions' once every item was decided")
check("compaction memory note exists", len(cmem) > 500, "%d chars" % len(cmem))

print("\n=== 5. no product code touched this turn (so no version bump) ===")
app = (ROOT / "deskpilot_web" / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
m = re.search(r'^VERSION\s*=\s*"([^"]+)"', app, re.M)
# A FLOOR, not a pin: VERSION is bumped once per turn by the owner's rule, so an equality check
# here goes red on every ship after the turn that wrote it.
_v = tuple(int(x) for x in m.group(1).split(".")) if m else (0,)
check("web deskpilot.py is at least 1.2.47 (the programme's start)", _v >= (1, 2, 47),
      m.group(1) if m else "?")

print("\n%s  %d passed, %d failed" % ("VERIFIED" if not fail else "FAILURES PRESENT", ok, fail))
sys.exit(1 if fail else 0)
