"""Keeps the computer from going to sleep while Keep going is on. The screen may turn off. Nothing of it stays behind when
DeskPilot ends or crashes: Windows ties it to a thread of DeskPilot, and on Linux it hangs on a pipe that DeskPilot holds."""
import shutil
import subprocess
import sys
import threading

WINDOWS = sys.platform == "win32"
INHIBIT = ["systemd-inhibit", "--what=idle:sleep", "--who=DeskPilot", "--why=Keep going is on", "--mode=block", "cat"]
KEEP, NORMAL = 0x80000001, 0x80000000        # ES_CONTINUOUS, with and without ES_SYSTEM_REQUIRED
PROBLEM = "The computer may go to sleep, because DeskPilot cannot keep it awake here. Turn off automatic sleep if you leave it alone."


def _set(flags):
    """What was set in this thread before, 0 = it did not work."""
    import ctypes
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes, call.restype = [ctypes.c_uint], ctypes.c_uint
    return call(flags)


class Awake:
    """One thread uses it."""

    def __init__(self):
        self._end = self._child = None
        self._on = self._failed = False

    def hold(self, on):
        if on == self._on:
            return
        self._on, self._failed = on, False
        if WINDOWS:
            if on:
                self._end = threading.Event()
                threading.Thread(target=self._stay, args=(self._end,), name="stay-awake", daemon=True).start()
            else:
                self._end.set()
        elif on:
            try:
                self._child = subprocess.Popen(INHIBIT, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                self._failed = True
        elif self._child:
            child, self._child = self._child, None
            child.stdin.close()
            threading.Thread(target=child.wait, daemon=True).start()

    def _stay(self, end):
        if not _set(KEEP):
            self._failed = True
        end.wait()
        _set(NORMAL)

    def problem(self):
        """Why the computer can go to sleep nevertheless, or ""."""
        gone = self._child.poll() is not None if self._child else not (WINDOWS or shutil.which(INHIBIT[0]))
        return PROBLEM if self._failed or gone else ""
