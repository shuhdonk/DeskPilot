"""Reclaim stale DeskPilot temp dirs.

Every harness script here mints a throwaway profile or scratch dir with
``tempfile.mkdtemp(prefix=...)``. Some of them clean up (the atexit + verdict-flag pattern in
``test_persistence.py``); most do not, and a suite that mints one dir per ``check()`` leaves
hundreds behind per run. On 2026-11-12 the accumulated debris measured **~8,500 dirs / 5.2 GB**,
dominated by five one-shot verifiers that each copy the 127 MB live profile.

Rather than teach 38 scripts to clean up after themselves - and then forget the 39th - this
sweeps by *prefix ownership*: a dir is deleted only when

  * its name is ``<prefix><8 chars>`` where ``prefix`` is one a workspace ``.py`` mints, and
  * it is older than ``MAX_AGE_H`` (default 24 h), so anything a live process could still be
    using is left alone.

That bounds the total regardless of which script leaks, including scripts written tomorrow.
Dirs whose prefix no workspace script claims are never touched - 355 such dirs existed on the
first run (``tmp_``, browser caches, installers) and all survived.

Usage
    py -3 _sweep_temp.py            # dry run, with per-prefix sizes (slow: it walks them)
    py -3 _sweep_temp.py --apply    # delete, no size accounting (fast)
    from _sweep_temp import sweep   # gate step: sweep(apply=True)
"""
import pathlib
import re
import shutil
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
WS = HERE.parent
# Where mkdtemp actually writes - the same call every leaking script uses, so the sweeper and
# the leakers cannot disagree. Do NOT build this from "%LOCALAPPDATA%": pathlib.expanduser()
# only expands `~`, so that literal stays verbatim and resolves to a non-existent RELATIVE
# path, which made scan() hit its missing-root early return and report "0 stale, 0 survived"
# - a green step that deleted nothing. tempfile is imported below for the same reason.
import tempfile as _tempfile
TMP = pathlib.Path(_tempfile.gettempdir())
MAX_AGE_H = 24.0

# Prefixes whose minting script has since been deleted from the tree, but whose leftovers are
# unambiguously ours (all five `prof_`/`geo_`/`hz_` dirs are full profile copies dated 2026-11-09).
ORPHAN_PREFIXES = ("prof_", "geo_", "hz_")

# <prefix>_<8 chars>: mkdtemp's default suffix is 8 chars from [a-z0-9_]. The core allows
# underscores - most prefixes here are multi-word (dp_v1133_, deskpilot_notes_, fs_copy_) and a
# core without `_` silently hid 52 of 167 prefixes on 2026-11-12. The gate's canary mints one
# dir per owned prefix and requires all of them to match, so that class of bug cannot recur.
_NAME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*?_)[0-9a-z_]{8}$")
_MINT_RE = re.compile(r'mkdtemp\(prefix=f?"([A-Za-z0-9_]+?)"')


def owned_prefixes(root=WS):
    """Every mkdtemp prefix any workspace script mints, normalised to end in `_`."""
    out = set(ORPHAN_PREFIXES)
    for py in pathlib.Path(root).rglob("*.py"):
        if "__pycache__" in py.parts:
            continue
        try:
            txt = py.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for p in _MINT_RE.findall(txt):
            out.add(p if p.endswith("_") else p + "_")
    return out


def _dir_bytes(p):
    tot = 0
    try:
        for f in p.rglob("*"):
            try:
                if f.is_file():
                    tot += f.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return tot


def scan(sizes=False, max_age_h=MAX_AGE_H, tmp=TMP, prefixes=None):
    """Return (victims, kept_recent, kept_foreign). victims = [(path, bytes, age_h)].

    `sizes=False` skips the per-file walk, which is the only slow part - the gate wants a
    count, not an accounting. `prefixes` overrides the ownership table (the gate's selftest
    owns its fixture prefixes; depending on the real table there would make it vacuous).
    """
    prefs = prefixes if prefixes is not None else owned_prefixes()
    now = time.time()
    victims, recent, foreign = [], 0, 0
    if not tmp.is_dir():
        # Deliberately NOT a silent empty result: a temp root that cannot be read means the
        # sweep is a no-op, and a no-op is indistinguishable from "nothing to clean".
        raise FileNotFoundError("temp root does not exist: %s" % tmp)
    for p in sorted(tmp.iterdir()):
        try:
            if not p.is_dir():
                continue
            m = _NAME_RE.match(p.name)
        except OSError:
            foreign += 1
            continue
        if not m or m.group(1) not in prefs:
            foreign += 1
            continue
        age_h = (now - p.stat().st_mtime) / 3600.0
        if age_h < max_age_h:
            recent += 1
            continue
        victims.append((p, _dir_bytes(p) if sizes else 0, age_h))
    return victims, recent, foreign


def sweep(apply=True, max_age_h=MAX_AGE_H, tmp=TMP, prefixes=None):
    """Delete stale dirs. Returns a dict for the gate's detail line; never raises."""
    t0 = time.time()
    try:
        victims, recent, foreign = scan(sizes=False, max_age_h=max_age_h,
                                        tmp=tmp, prefixes=prefixes)
    except Exception as e:
        return {"ok": False,
                "detail": "cannot scan %s: %s: %s" % (tmp, type(e).__name__, e)}
    removed = held = 0
    for p, _, _ in victims:
        if not apply:
            continue
        try:
            shutil.rmtree(p)
            removed += 1
        except OSError:
            held += 1
    return {"ok": True,
            "removed": removed, "held": held,
            "stale": len(victims), "recent": recent, "foreign": foreign,
            "seconds": round(time.time() - t0, 1),
            "detail": "%d stale swept, %d recent kept, %d not ours, %d held, %.1fs"
                      % (len(victims), recent, foreign, held, time.time() - t0)}


def main(argv):
    apply = "--apply" in argv
    t0 = time.time()
    victims, recent, foreign = scan(sizes=not apply, max_age_h=MAX_AGE_H)
    tot = sum(s for _, s, _ in victims)
    print("%s %d dirs%s  (left alone: %d recent, %d not ours)"
          % ("WOULD DELETE" if not apply else "DELETING",
             len(victims), ", %.2f GB" % (tot / 2**30) if not apply else "",
             recent, foreign))
    if not apply:
        by = {}
        for p, s, _ in victims:
            k = _NAME_RE.match(p.name).group(1)
            e = by.setdefault(k, [0, 0])
            e[0] += 1
            e[1] += s
        for k, (n, s) in sorted(by.items(), key=lambda kv: -kv[1][1]):
            print("   %-14s n=%-5d %8.1f MB" % (k, n, s / 2**20))
        print("\ndry run - pass --apply to delete (%.1fs to measure)" % (time.time() - t0))
        return 0
    r = sweep(apply=True, max_age_h=MAX_AGE_H)
    free = shutil.disk_usage(str(TMP))[2] / 2**30
    print("done: %d removed, %d still held, free now %.2f GB" % (r["removed"], r["held"], free))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
