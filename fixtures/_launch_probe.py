# -*- coding: utf-8 -*-
"""Launch probe used by _gate.py step 10. Bounded, self-terminating, ISOLATED.

Isolation is not optional: `_web_profile()` resolves to %LOCALAPPDATA%\\DeskpilotWeb and the
single-instance lock is taken on that directory, so a probe launched with the real
environment would either refuse to start (the owner's window already holds the lock) or -
worse - share a store with a live app. Overriding LOCALAPPDATA FOR THE CHILD relocates every
derived path at once: profile, settings, chats, backup dir and lock file. The parent keeps
its own environment untouched.

Sampling runs on its own thread because stdout here is a PIPE: CPython block-buffers a
non-tty stdout, so reading line-by-line blocks until the child flushes or exits - which is
how an earlier revision of this probe reported "0 windows" for a launch that had plainly
opened one. `-u` unbuffers it anyway; the thread means the measurement never depends on it.

Prints exactly the markers _gate.py greps for: NEW windows / Traceback / RESULT / EXITED.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIMEOUT = 90.0


def visible_windows(pid: int) -> int:
    """Count non-child, visible top-level windows owned by `pid`."""
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            got = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(got))
            style = user32.GetWindowLongW(hwnd, -16)          # GWL_STYLE
            if got.value == pid and not (style & 0x40000000):  # skip WS_CHILD
                found.append(hwnd)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(cb, 0)
    except Exception:
        return -1
    return len(found)


def main() -> int:
    profile = Path(tempfile.mkdtemp(prefix="dp_launchprobe_"))
    env = dict(os.environ)
    env["LOCALAPPDATA"] = str(profile)          # child-only: moves profile + lock
    env["PYTHONIOENCODING"] = "utf-8"

    t0 = time.time()
    proc = subprocess.Popen(
        [sys.executable, "-u", str(HERE / "web_main.py"), "--autoexit", "12"],
        cwd=str(HERE), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace")

    peak = 0
    stop = threading.Event()

    def sample():
        nonlocal peak
        while not stop.is_set():
            n = visible_windows(proc.pid)
            if n > peak:
                peak = n
            time.sleep(0.2)

    sampler = threading.Thread(target=sample, daemon=True, name="win-sample")
    sampler.start()
    try:
        out, _ = proc.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        print("TIMEOUT - killing")
        proc.kill()
        out, _ = proc.communicate()
    finally:
        stop.set()
        sampler.join(timeout=2)

    lines = (out or "").splitlines()
    for ln in lines[:26]:
        print("   |", ln[:150])

    time.sleep(1.0)
    still = subprocess.run(["tasklist", "/FI", "PID eq %d" % proc.pid],
                           capture_output=True, text=True).stdout or ""
    left = str(proc.pid) in still
    tb = [ln for ln in lines if "Traceback" in ln]

    print("NEW windows: %d (baseline %d)" % (peak, visible_windows(os.getpid())))
    if tb:
        print("Traceback found:")
        for ln in tb[:6]:
            print("   ", ln)
    if left:
        print("still left running: pid", proc.pid)

    ok = peak >= 1 and not tb and proc.returncode == 0 and not left
    print("RESULT: %s (rc=%s, %.1fs, profile=%s)"
          % ("OK" if ok else "FAIL", proc.returncode, time.time() - t0, profile.name))
    print("EXITED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
