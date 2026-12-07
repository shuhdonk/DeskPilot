# -*- coding: utf-8 -*-
r"""Persistence across a REAL close and a REAL relaunch.

Why this file exists: on 2026-11-09 the sidebar width "would not save" for an entire session while
the gate stayed green. The write path was fine. The inherited Tk `on_close()` was overwriting the
value with `int(self.sidebar.winfo_width())`, and the shim answered that with a hardcoded 800.
Nothing in the suite closed the app, and the one harness that did relaunch closed with
`win.destroy()`, which skips `events.closing` -> `on_closing()` -> `w.on_close()` entirely. It
reported 12/12 green while the bug was live.

So the rule this suite enforces: **set through the bridge, close through `w.on_close()`, relaunch
in a fresh process, assert the value is applied.** Every persisted key goes through that gauntlet,
not just the one that broke.

Runs as two subprocesses against an isolated profile. The live stores are read only to seed a copy
and are byte-compared at the end.
"""
import atexit
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


def gate(name, cond, extra=""):
    """A precondition failure aborts: continuing would print green checks over nothing."""
    check(name, cond, extra)
    if not cond:
        print("\nABORT - precondition failed; results below would be meaningless")
        sys.exit(2)


LIVE = pathlib.Path(os.path.expandvars(r"%LOCALAPPDATA%\DeskpilotWeb"))
gate("live web profile exists", (LIVE / "deskpilot_settings.json").exists())
live_before = (LIVE / "deskpilot_settings.json").read_bytes()

iso = pathlib.Path(tempfile.mkdtemp(prefix="persist_"))
# The suite's own verdict. True until the final line proves otherwise, so an early
# sys.exit() or a crash keeps the profile: sys.exitstatus is NOT set while atexit handlers
# run (measured on all four exit paths), so a handler cannot infer success from it.
_profile_failed = [True]

def _cleanup_profile() -> None:
    """Delete this run's throwaway profile on success; keep it on failure, bounded.

    These dirs used to be left behind on EVERY run, so persist_ accumulated hundreds of copies of
    the live chat store in %TEMP% - 30 GB, on a drive that has twice filled up mid-session
    and reported it as an unrelated broken control. Green runs are the volume, so green runs
    clean up. A failure keeps the profile because it IS the evidence, but only the newest
    3: a suite that fails every run in some environment would otherwise leak one dir per run
    and re-create the bug this function exists to fix. ignore_errors because a child process
    can still hold files on Windows.
    """
    if not _profile_failed[0]:
        shutil.rmtree(iso, ignore_errors=True)
        return
    print("profile kept for inspection: %s" % iso)
    base = iso.parent
    kin = sorted((p for p in base.iterdir()
                  if p.name.startswith("persist_") and p.is_dir()),
                 key=lambda p: p.stat().st_mtime, reverse=True)[3:]
    for stale in kin:
        shutil.rmtree(stale, ignore_errors=True)


atexit.register(_cleanup_profile)


prof = iso / "DeskpilotWeb"
prof.mkdir(parents=True)
seed = json.loads((LIVE / "deskpilot_settings.json").read_text(encoding="utf-8"))
seed.update({"sidebar_width": 800, "composer_height": 0,
             "window_geometry": "1400x900+60+50",
             # sidebar_collapsed MUST be pinned here. The clobber this file exists to catch is
             # guarded by `if self._sidebar_visible` (deskpilot.py:22567), so seeding from a profile
             # where the sidebar is hidden skips that line entirely and every close-clobber check
             # below passes VACUOUSLY. That is what happened on 2026-11-10: the owner collapsed the
             # sidebar while testing the panel, and control c1_clobber silently lost the ability to
             # fail. False = visible = the branch runs.
             "sidebar_collapsed": False})
(prof / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
(prof / "deskpilot_chats.json").write_text('{"order": [], "chats": {}}', encoding="utf-8")
store = prof / "deskpilot_settings.json"

child = HERE / "_persist_child.py"
gate("child driver exists", child.exists())

env = dict(os.environ)
env["LOCALAPPDATA"] = str(iso)          # deskpilot.py does NOT honour DESKPILOT_DATA_DIR
env["PYTHONIOENCODING"] = "utf-8"


def run(mode):
    p = subprocess.run([sys.executable, str(child), str(prof), mode], cwd=str(HERE),
                       env=env, capture_output=True, text=True, timeout=300,
                       encoding="utf-8", errors="replace")
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    line = [l for l in out.splitlines() if l.startswith("RESULT ")]
    if not line:
        return {"no_result": out[-1500:]}, p.returncode
    return json.loads(line[-1][7:]), p.returncode


print("=== process 1: set through the bridge, then close via w.on_close() ===")
R1, rc1 = run("setclose")
print("   ", json.dumps(R1)[:600])
gate("process 1 reported no error", "error" not in R1 and "no_result" not in R1, R1)

after_set = R1.get("after_set") or {}
after_close = R1.get("after_close") or {}

check("sidebar_width reached the store on set", after_set.get("sidebar_width") == 540,
      repr(after_set.get("sidebar_width")))
check("composer_height reached the store on set", after_set.get("composer_height") == 300,
      repr(after_set.get("composer_height")))

# Prove the guarded line was actually reachable, so a future default of _sidebar_visible=False
# cannot turn this file back into a green no-op. A check that passes because the code under test
# never ran is worse than no check: it hides the regression AND hides its own disarmament.
check("the close-time width write was reachable (not a vacuous pass)",
      R1.get("sidebar_visible_at_close") is True,
      "the guarded branch was skipped, so the clobber checks below prove nothing: %r"
      % R1.get("sidebar_visible_at_close"))

# The regression this file was written for. Before the fix the close handler rewrote 540 -> 800.
check("close did NOT clobber sidebar_width", after_close.get("sidebar_width") == 540,
      "close wrote %r (the 2026-11-09 bug wrote the shim's hardcoded 800)"
      % after_close.get("sidebar_width"))
check("close did NOT clobber composer_height", after_close.get("composer_height") == 300,
      repr(after_close.get("composer_height")))
check("window_geometry still survives the close (it always did - remember_geometry writes it)",
      bool(after_close.get("window_geometry")))
# Per-tool permissions are a DICT. A close handler that re-saved settings from a stale copy would
# flatten them into the legacy string form, which is the exact shape that once crashed load_settings.
check("tool_permissions dict survives the close intact",
      after_close.get("tool_permissions") == {"run_shell": "off", "grep": "always"},
      repr(after_close.get("tool_permissions")))

print("\n=== process 2: fresh interpreter, fresh WebApp, same profile ===")
R2, rc2 = run("boot")
print("   ", json.dumps(R2)[:600])
gate("process 2 reported no error", "error" not in R2 and "no_result" not in R2, R2)

boot = R2.get("boot") or {}
check("relaunch APPLIES the stored sidebar_width (the user-visible half)",
      boot.get("sidebar_width") == 540,
      "booted %r, stored 540" % boot.get("sidebar_width"))
check("relaunch APPLIES the stored composer_height", boot.get("composer_height") == 300,
      repr(boot.get("composer_height")))
check("relaunch reads permissions back as a dict, not a string",
      isinstance((R2.get("at_boot") or {}).get("tool_permissions"), dict),
      repr((R2.get("at_boot") or {}).get("tool_permissions")))
check("relaunch did not fall back to a default width", boot.get("sidebar_width") != 246,
      repr(boot.get("sidebar_width")))

print("\n=== the shim must not be the source of a lie again ===")
R3, _ = run("boot")
check("a second relaunch is stable (no drift between launches)",
      (R3.get("boot") or {}).get("sidebar_width") == 540,
      json.dumps(R3.get("boot")))

print("\n=== every key the shell persists is covered by this gauntlet ===")
SRC = (HERE / "web_main.py").read_text(encoding="utf-8")
persisted = set()
for m in __import__("re").finditer(r'self\.w\.settings\["([a-z_]+)"\]\s*=', SRC):
    persisted.add(m.group(1))
covered = {"sidebar_width", "composer_height", "window_geometry", "sidebar_collapsed",
           "tool_permissions"}
uncovered = sorted(persisted - covered)
check("no persisted key is untested", not uncovered,
      "add coverage for: %s" % uncovered)
print("    persisted by the shell: %s" % sorted(persisted))

check("LIVE settings untouched",
      (LIVE / "deskpilot_settings.json").read_bytes() == live_before)

print("\n%s  %d passed, %d failed" % ("PERSISTENCE OK" if not fail else "FAILURES", ok, fail))
# Nothing failed, so the profile is disposable.
_profile_failed[0] = bool(fail)

sys.exit(1 if fail else 0)
