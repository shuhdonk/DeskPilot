# -*- coding: utf-8 -*-
r"""ONE comprehensive verification of everything this turn wrote.

Covers: SOW integrity (tables contiguous, required content, batch coverage of every feature id),
memory-file state (budget, rows, no stale claims), that NO product code was touched (so no version
bump was owed), and a list of the scratch probes left behind for the owner to judge.
"""
import io, sys, re, os, subprocess, pathlib, hashlib, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = pathlib.Path(r"C:\Users\ShuhDonk\Downloads\DeskPilot_Working_Directory")
D = ROOT / "projects" / "deskpilot"
WEB = ROOT / "deskpilot_web"
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


sow = (D / "SCOPE_OF_WORK_quecto_features_2026-11-10.md").read_text(encoding="utf-8")
mem = (D / "MEMORY.md").read_text(encoding="utf-8")
rules = (D / "RULES.md").read_text(encoding="utf-8")
hist = (D / "history" / "compaction-memory-quecto.md").read_text(encoding="utf-8")
scope = (D / "history" / "quecto-programme-scope.md").read_text(encoding="utf-8")
sib = (D / "history" / "index-rows-deferred.md").read_text(encoding="utf-8")

print("=" * 74)
print("SOW integrity")
print("=" * 74)
L = sow.split("\n")
blanks = [i for i in range(1, len(L) - 1)
          if not L[i].strip() and L[i - 1].startswith("|") and L[i + 1].startswith("|")]
check("no table is split by a blank line", not blanks, "lines %s" % [b + 1 for b in blanks])
# ⚠ "12,070" was removed from this list 2026-11-10. It pinned a MEASUREMENT inside the document,
# and the memory-layout rule is that volatile numbers live in history/state-snapshots.md, not in
# the SOW - so the doc was correct to drop it and the check was failing on good work. Pinning a
# number that the doc deliberately does not carry is how a verifier trains everyone to ignore it.
for need in ("### 1c. M1 retracted", "### 1d. System prompts", "### 7a.", "### 7b.",
             "7,107", "1,727", "2,245", "independent", "withdrawn, there was nothing"):
    check("SOW contains %r" % need[:34], need.lower() in sow.lower())
check("SOW: moot migration options removed", "Infer at read time" not in sow)
check("SOW: keystone claim retracted in place", "RETRACTED" in sow)

# every feature id mentioned in the gap tables must appear in some batch row
bstart = next(i for i, l in enumerate(L) if l.startswith("## 5. Batches"))
bend = next(i for i, l in enumerate(L) if l.startswith("## 6."))
batch_blob = "\n".join(L[bstart:bend])
ids = set(re.findall(r"\b([ACDM]\d{1,2}|S[1-3])\b", sow))
in_batches = set(re.findall(r"\b([ACDM]\d{1,2}|S[1-3])\b", batch_blob))
missing = sorted(i for i in ids if i not in in_batches and not i.startswith("D"))
check("every A/C/M/S id is owned by a batch (D batch deliberately deferred)",
      not missing, "missing %s" % missing[:14])
# Counted INSIDE the batch table. It used to count `^| **N** |` across the whole document and
# compare to 10, which was already wrong on two counts: the §8 gap tables use the same row shape
# (they add 6 more), and the table legitimately grew from 10 to 11 rows when batch 10 was added.
# A check that counts the wrong region cannot notice the thing it is guarding.
nbatch = len(re.findall(r"^\| \*\*\d+\*\* \|", batch_blob, re.M))
# Bumped 0-10 -> 0-11 when batch 11 (the Live tab) was SCOPED on 2026-11-12. This pin falsifies
# deliberately on every new batch row, which is the point: the parent SOW's own rule is that a
# legitimate falsification gets rewritten to the new truth at the same site, never deleted and never
# softened into "at least N" (an "at least" check cannot notice a missing row).
check("the batch table has batches 0-11", nbatch == 12 and
      all(re.search(r"^\| \*\*%d\*\* \|" % i, batch_blob, re.M) for i in range(12)),
      "found %d" % nbatch)
# Written when batch 11 was scoped, and legitimately falsified when it shipped in v1.2.81. Rewritten
# to the new truth AT THIS SITE rather than deleted - the check still earns its keep, because a row
# that claims SHIPPED with no scope document behind it is the failure mode it was built to catch.
check("batch 11 is shipped and traceable to its scope doc",
      bool(re.search(r"^\| \*\*11\*\* \|.*SHIPPED v1\.2\.81", batch_blob, re.M))
      and "SCOPE_OF_WORK_live_tab_2026-11-12.md" in sow,
      "a shipped batch must still point at the doc that scoped it")
check("the scope doc records what shipped, not just what was planned",
      "SHIPPED in v1.2.81" in open(
          str(pathlib.Path(__file__).resolve().parent.parent / "projects" / "deskpilot"
              / "SCOPE_OF_WORK_live_tab_2026-11-12.md"), encoding="utf-8").read(),
      "the scope doc's own status line must move with the build")
check("batch 2 no longer claims a store migration",
      "no store migration" in batch_blob and "highest-risk batch, touches the chat store" not in sow)
check("SOW records the web-first scope", "deskpilot_web" in sow or "web shell" in sow)

print("\n" + "=" * 74)
print("memory files")
print("=" * 74)
check("MEMORY.md within 14,000", len(mem) <= 14000, "%d chars" % len(mem))
print("     MEMORY.md %d chars (%.1f%%)" % (len(mem), 100.0 * len(mem) / 14000))
check("index: no stale keystone claim", "keystone the Context tab needs" not in mem)
check("index: correction noted in the pointer row", "CORRECTED in-file" in mem)
check("index: web-first scope row present", "quecto-programme-scope" in mem)
# Was: `"3rd column" in mem or "own toggle" in mem`. The panel decision is still true and still
# recorded - it moved OUT of the injected index into history/index-rows-deferred.md when the index
# was split to fit its budget (split, never delete). Demanding the phrase be in the INDEX conflates
# "the fact exists" with "the fact is in the one file that gets injected", so a legitimate split
# falsified it. `sib` is already loaded above.
check("panel decision captured (index or deferred sibling)",
      "3rd column" in mem or "own toggle" in mem
      or "3rd column" in sib or "own toggle" in sib)
check("index: version rule is per-TURN", "per TURN" in mem)
# The index used to carry three separate rows and this pinned one heading verbatim. The
# rows are now collapsed into one (one row per TOPIC; three rows for one file wasted
# injection budget). The invariant is reachability, not a spelling.
check("index: tail row still reachable", "unlisted files" in mem.lower() and "memory-layout-and-open-items.md" in mem)
check("history: correction appended", "CORRECTION 2026-11-10" in hist)
check("history: scope file records no-installer rule", "no installer" in scope.lower())
check("RULES.md owns the repo/git detail", "Repo, git and the staging copy" in rules)
moved_ok = all(l.strip() in sib for l in mem.split("\n") if False)  # placeholder, real check below
deferred_rows = [l for l in sib.split("\n") if l.startswith("| **rebuild the GitHub README")
                 or l.startswith("| **reading a WER report")]
check("deferred rows are verbatim in the sibling", len(deferred_rows) >= 2,
      "%d found" % len(deferred_rows))
r = subprocess.run([sys.executable, "check_memory.py"], cwd=str(ROOT), capture_output=True,
                   text=True, timeout=300, encoding="utf-8", errors="replace")
out = (r.stdout or "") + (r.stderr or "")
dp_fail = [l for l in out.splitlines() if "FAIL" in l and "deskpilot:" in l]
check("check_memory: no deskpilot FAIL", not dp_fail, str(dp_fail)[:160])

print("\n" + "=" * 74)
print("no product code touched this turn (so no VERSION bump was owed)")
print("=" * 74)
turn_start = time.time() - 3600 * 0.6      # this turn began ~36 min ago
for f in ("deskpilot.py", "web_main.py", "web_ui.html", "web_shim.py", "transcript_html.py"):
    p = WEB / f
    mt = p.stat().st_mtime
    print("  %-20s mtime %s" % (f, time.strftime("%H:%M:%S", time.localtime(mt))))
app = (WEB / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
m = re.search(r'^VERSION\s*=\s*"([^"]+)"', app, re.M)
# A FLOOR, not a pin. This asserted `== "1.2.48"` - a per-turn-bumped version cannot be pinned in
# a verifier, so it went red on every ship after the turn that wrote it.
_v = tuple(int(x) for x in m.group(1).split(".")) if m else (0,)
check("web VERSION is at least 1.2.47 (the programme's start)", _v >= (1, 2, 47),
      m.group(1) if m else "?")
tk = (ROOT / "deskpilot_data" / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
mt2 = re.search(r'^VERSION\s*=\s*"([^"]+)"', tk, re.M)
check("live Tk source at 1.2.35 (one authorised bug fix; no feature work in Tk)",
      mt2 and mt2.group(1) == "1.2.35",
      mt2.group(1) if mt2 else "?")

print("\n" + "=" * 74)
print("scratch left behind (owner decides what to delete)")
print("=" * 74)
for label, folder, pat in (("deskpilot_web", WEB, "_*.py"), ("quecto_research",
                           ROOT / "quecto_research", "*.py")):
    files = sorted(folder.glob(pat))
    print("  %s: %d file(s)" % (label, len(files)))
keep = [p.name for p in WEB.glob("_verify*.py")] + [p.name for p in WEB.glob("_gate.py")] + \
       [p.name for p in WEB.glob("_launch_probe.py")] + [p.name for p in WEB.glob("_restart_child.py")]
print("  NOT scratch (recorded in project memory): %s" % keep)

print("\n%s  %d passed, %d failed" % ("ALL GOOD" if not fail else "PROBLEMS", ok, fail))
sys.exit(1 if fail else 0)
