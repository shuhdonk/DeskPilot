r"""Keep the project root clean: archive dead backups, drop regenerable scratch.

Owner rule, 2026-11-13: *"any scripts/files that are used while you are working needs to be in its
own dedicated folder, not cluttering up the main project folder."* The trigger was the audit this
tool replaces: **354 unreferenced files / 15.7 MB** sitting next to the code in `deskpilot_web\`,
found only because free space had dropped.

⚠ Raw docstring on purpose: the path above ends in a backslash, and a non-raw string makes that an
invalid escape sequence - a SyntaxWarning, which the gate compiles with -W error, so the tool that
enforces the rule would itself fail the gate.

Two dispositions, deliberately different:

  ARCHIVE  a backup whose contents are still valuable. There is **no git binary on this box**
           (git runs on the owner's other PC; the workspace holds only a staging copy), so
           `deskpilot.py.pre-*` / `.bak` are the ONLY rollback for a 1.47 MB source file. Those
           move to `_archive/<version>/`, where `<version>` is read from the `VERSION = "x.y.z"`
           line INSIDE the file - measured, never inferred from the filename suffix, which lies
           (`pre-finalpass` is 1.2.34, `pre-b10` is 1.2.74). The newest few stay in place.

  DELETE   a probe script and its output. `_x9.py` + `_x9.txt` pairs and `.pyc` are regenerable in
           seconds, so archiving them would just relocate the clutter.

A file is only touched if it is UNREFERENCED. "Referenced" means its name appears in another file
anywhere in the project or in the DeskPilot project docs - the gate, the fixture set, the control
harness, a test suite, the installer, or a `.md`. That test is leaky in the SAFE direction: a doc
that merely mentions a filename keeps the file in place. `check_scratch_hygiene()` in `_gate.py`
imports `scratch_in_root()` from here so the rule and the enforcement cannot disagree.

Usage
    py -3 _tidy.py              # dry run: report what would move or go
    py -3 _tidy.py --apply      # do it
    py -3 _tidy.py --root <dir> # another project
"""
import pathlib
import re
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
WS = HERE.parent
DOCS = WS / "projects" / "deskpilot"
ARCHIVE_KEEP_IN_PLACE = 3          # newest deskpilot.py backups stay where they are
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]+\.(py|txt|log|json|html|png|bak|pyc)$")
_SCRATCH_RE = re.compile(r"^(_[A-Za-z0-9][A-Za-z0-9_]*|tmp_[A-Za-z0-9_]+)\.(py|txt|log|json)$")
_VER_RE = re.compile(rb'VERSION\s*=\s*"([0-9.]+)"')

# Shipped or load-bearing regardless of what a doc happens to mention.
ALWAYS_KEEP = {
    "deskpilot.py", "web_main.py", "web_ui.html", "web_shim.py", "web_dialogs.py",
    "transcript_html.py", "transcript_buffer.py", "migrate_to_web.py", "_tidy.py",
    "_gate.py", "_browser.py", "_launch_probe.py", "_sync_fixtures.py",
    "_negative_control.py", "_sweep_temp.py", "_persist_child.py", "_sow_verify.py",
    "_final_verify.py",
}


def _corpus(base):
    """(path, text) for every file that could reference another file by name.

    Kept as (path, text) rather than one joined string so a candidate can be excluded by IDENTITY.
    ⚠ The first version joined everything and then did `corpus.replace(p.name, "")` to stop a file
    matching itself - which also deleted every OTHER file's reference to it, so anything genuinely
    used by the gate looked unreferenced and was queued for deletion. Exclude the file, never the
    name.
    """
    out = []
    srcs = list(base.rglob("*.py")) + list(base.rglob("*.html")) + list(base.rglob("*.cmd"))
    srcs += list((WS / "installer").glob("*.py")) + list((WS / "installer").glob("*.iss"))
    if DOCS.is_dir():
        srcs += list(DOCS.rglob("*.md"))
    srcs += list(WS.glob("*.md"))
    for p in srcs:
        try:
            out.append((p, p.read_text(encoding="utf-8", errors="replace")))
        except (OSError, UnicodeDecodeError):
            continue
    return out


def _is_scratch(name, extra_keep=frozenset()):
    if name in ALWAYS_KEEP or name in extra_keep or name.startswith("test_"):
        return False
    if name.endswith((".cmd", ".bat", ".md", ".iss")):
        return False
    return bool(_SCRATCH_RE.match(name) or name.endswith((".bak", ".pyc")) or ".pre-" in name)


def classify(base=HERE, extra_keep=frozenset()):
    """Return (archive, delete, kept_referenced) as lists of Path in the project root.

    `extra_keep` is how the gate passes its own FIXTURE_NAMES in. ⚠ They must come from the CALLER
    rather than being imported here: `_gate` imports `_tidy`, so a module-level import the other way
    is circular, and duplicating the list is exactly the drift that made the first version flag
    eleven protected `_verify_*.py` fixtures as scratch. Single source of truth, passed down.
    """
    base = pathlib.Path(base)
    extra_keep = frozenset(extra_keep)
    # ⚠ No extension filter on candidates. An earlier version required the name to match a fixed
    # set of extensions, which made every `.pre-<tag>` backup INVISIBLE - the trailing tag (b7,
    # ui9, zzz) is not an extension, so `deskpilot.py.pre-b7` matched nothing and was silently
    # skipped by both the archive list and the gate check. `_is_scratch` is the real filter.
    cands = [p for p in sorted(base.iterdir())
             if p.is_file() and _is_scratch(p.name, extra_keep)]
    if not cands:
        return [], [], []

    # ONE pass over the corpus, testing every candidate name against each file. The first version
    # rebuilt the whole corpus string per candidate - `"".join(t for q, t in corpus if q != p)` -
    # to exclude a file matching itself. The corpus is every .py/.html/.cmd/.md in the workspace,
    # tens of MB, so ~200 candidates meant minutes of allocation and made the GATE hang for 10-15
    # minutes per run (owner-reported 2026-11-13, with the tool call visibly stuck at
    # "Running..."). Self-exclusion is now a path comparison inside the single pass below.
    names = {p.name for p in cands}
    refs = {n: set() for n in names}
    for q, text in _corpus(base):
        for n in names:
            if n in text:
                refs[n].add(q)

    archive, delete, referenced = [], [], []
    for p in cands:
        # Referenced by any OTHER file? Then it is not dead.
        if any(o != p for o in refs[p.name]):
            referenced.append(p)
            continue
        if _backup_of_real_source(p.name, extra_keep):
            archive.append(p)
        else:
            delete.append(p)
    return archive, delete, referenced


def _backup_of_real_source(name, extra_keep=frozenset()):
    """Is this a backup of something worth rolling back to?

    The first dry run got this wrong: it archived every `.bak`, which meant `_b0.py.bak`,
    `_d10.py.bak` and 90-odd others - backups OF probe scripts - were preserved as if they were
    history. A backup of scratch is still scratch, and archiving it just relocates the clutter
    instead of removing it. Only a backup whose stem is a real source or tool file is worth
    keeping: `deskpilot.py.pre-b7`, `_gate.py.bak`, `web_ui.html.pre-ui9`.
    """
    stem = re.sub(r"(\.pre-[A-Za-z0-9]+)?$", "", name)
    stem = re.sub(r"\.bak$", "", stem)
    if not _is_scratch(stem, extra_keep):
        return True
    # `_gate.py` and friends are underscore-prefixed but load-bearing, and _is_scratch also
    # excludes fixtures/tests - so anything still flagged after that is genuinely scratch.
    return stem in ALWAYS_KEEP or stem.startswith("test_")


def version_of(p):
    """The VERSION declared INSIDE a backup, or None. Never inferred from the filename."""
    try:
        m = _VER_RE.search(p.read_bytes()[:300_000])
    except OSError:
        return None
    return m.group(1).decode() if m else None


def scratch_in_root(base=HERE, extra_keep=frozenset()):
    """Names the gate should flag: scratch sitting in a project root, unreferenced.

    Backups kept in place by the retention rule are excluded, so the gate and this tool agree:
    `_tidy.py --apply` always makes `check_scratch_hygiene()` pass.
    """
    base = pathlib.Path(base)
    archive, delete, _ = classify(base, extra_keep)
    keep = set(_newest(base, "deskpilot.py"))
    return sorted(p.name for p in archive + delete if p.name not in keep)


def _newest(base, stem):
    """The ARCHIVE_KEEP_IN_PLACE newest `stem.pre-*`/`stem.bak` names, by mtime."""
    base = pathlib.Path(base)
    cands = [p for p in base.iterdir()
             if p.is_file() and p.name.startswith(stem + ".")
             and (".pre-" in p.name or p.name.endswith(".bak"))]
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.name for p in cands[:ARCHIVE_KEEP_IN_PLACE]]


def _fixture_names():
    """FIXTURE_NAMES from the gate, best-effort, so a standalone run agrees with the gate.

    ⚠ Read with ast.parse, NOT by importing _gate. _gate.py reassigns sys.stdout at module level
    (`sys.stdout = io.TextIOWrapper(sys.stdout.buffer, ...)`), and when that replacement is later
    garbage-collected it closes the buffer it wrapped - which is the SAME buffer this process is
    already writing to. So importing the gate to read one constant kills stdout mid-run with
    "I/O operation on closed file". Confirmed by an actual crash, not theorised.
    On any failure we return empty and rely on the reference check, the conservative direction.
    """
    try:
        import ast
        src = (HERE / "_gate.py").read_text(encoding="utf-8", errors="replace")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Assign) and any(
                    getattr(t, "id", None) == "FIXTURE_NAMES" for t in node.targets):
                return frozenset(e.value for e in node.value.elts
                                 if isinstance(e, ast.Constant) and isinstance(e.value, str))
    except Exception:
        pass
    return frozenset()


def tidy(base=HERE, apply=False, extra_keep=frozenset()):
    """Archive + delete. Returns a report dict; never raises on a single locked file."""
    base = pathlib.Path(base)
    archive, delete, referenced = classify(base, extra_keep)
    keep = set(_newest(base, "deskpilot.py"))
    moving = [p for p in archive if p.name not in keep]
    rep = {"archived": 0, "deleted": 0, "kept_backups": sorted(keep),
           "referenced_kept": len(referenced), "errors": []}
    # ⚠ Built BEFORE anything moves. The first --apply run crashed with FileNotFoundError after
    # already moving files, because these lists called p.stat() on paths that had just been
    # relocated. A tool that mutates the tree must snapshot its own report first, or a partial run
    # looks like a total failure and you cannot tell what actually moved.
    rep["to_archive"] = [(p.name, version_of(p) or "_undated", p.stat().st_size) for p in moving]
    rep["to_delete"] = [(p.name, p.stat().st_size) for p in delete]

    if apply:
        adir = base / "_archive"
        for p in moving:
            v = version_of(p) or "_undated"
            try:
                (adir / v).mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(adir / v / p.name))
                rep["archived"] += 1
            except OSError as e:
                rep["errors"].append("%s: %s" % (p.name, type(e).__name__))
        for p in delete:
            try:
                p.unlink()
                rep["deleted"] += 1
            except OSError as e:
                rep["errors"].append("%s: %s" % (p.name, type(e).__name__))

    return rep


def main(argv):
    apply = "--apply" in argv
    base = HERE
    if "--root" in argv:
        base = pathlib.Path(argv[argv.index("--root") + 1])
    r = tidy(base, apply=apply, extra_keep=_fixture_names())
    verb = "ARCHIVING" if apply else "would archive"
    print("%s %d backup(s) into %s\\_archive\\<version>\\:"
          % (verb, len(r["to_archive"]), base.name))
    for n, v, s in sorted(r["to_archive"], key=lambda x: x[1]):
        print("   %-36s -> %s  %9d B" % (n, v, s))
    print("%s %d regenerable scratch file(s):"
          % ("DELETING" if apply else "would delete", len(r["to_delete"])))
    tot = sum(s for _, s in r["to_delete"])
    print("   %.1f MB total; first 12: %s"
          % (tot / 2**20, ", ".join(n for n, _ in sorted(r["to_delete"])[:12])))
    print("KEPT IN PLACE (live rollback, newest %d): %s"
          % (ARCHIVE_KEEP_IN_PLACE, ", ".join(r["kept_backups"]) or "none"))
    print("KEPT (referenced by the gate, a test, the installer or a doc): %d"
          % r["referenced_kept"])
    if r["errors"]:
        print("ERRORS: %s" % "; ".join(r["errors"][:6]))
    if not apply:
        print("\ndry run - pass --apply to act")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
