"""Temp folders that go away by themselves, all in %TEMP%/dp-temp/.

run-<random>: one for each running program, for what is needed only while it runs. The app and its tests use it.
It goes when the program ends.
cmd-<random>: one for the commands of one piece of work (Commands). It goes when the work is over.

What a crash or a kill leaves behind goes at a later start: a folder is in use for as long as its program holds
the lock on the file in it, and the folder of a command also for as long as a program that it started runs.
"""
import atexit
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path


def name_for(user) -> str:
    """Short: Windows allows 260 characters for a whole path. On Linux all users share one temp folder."""
    return "dp-temp" if user is None else "dp-temp-%d" % user


NAME, LOCK, OURS = name_for(getattr(os, "getuid", lambda: None)()), "in-use", "run-"
COMMANDS, KEYS = "cmd-", ("TEMP", "TMP", "TMPDIR")
STARTING_S = 60                 # younger folders are left alone: their program may not hold the lock yet
DAY_S = 24*3600                 # what commands made may still be wanted: a report that is opened later
PAUSE_S = 6*3600                # one command may leave a file for the next, so no new folder in the middle of work
AGAIN_S = (0, 2, 10)            # a program that was just stopped may need a moment to let go of its files
_own = _held = None
_guard = threading.Lock()


def folder() -> Path:
    """This program's own temp folder."""
    global _own, _held
    with _guard:
        if _own is None:
            root = Path(tempfile.gettempdir())/NAME
            try:
                _own, _held = _new(root)
                threading.Thread(target=sweep, args=(root,), daemon=True, name="dp-temp").start()
            except OSError:                     # an ordinary one then: no next start will look for it
                _own = Path(tempfile.mkdtemp())
        return _own


def _new(root, kind=OURS):
    """(a folder in the root, its lock)"""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _is_ours(root):
        raise OSError("not a folder of this user")
    own = Path(tempfile.mkdtemp(prefix=kind, dir=root))
    held = None
    try:
        held = open(own/LOCK, "a+b")
        hold(held)
    except OSError:
        if held:
            held.close()
        remove(own)
        raise
    return own, held


def _is_ours(path) -> bool:
    """A real folder of this user. Behind a link could be anything."""
    about = os.lstat(path)
    if os.name == "nt":
        return stat.S_ISDIR(about.st_mode) and not about.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISDIR(about.st_mode) and about.st_uid == os.getuid()


def everything() -> None:
    """All temp files of this program and of the programs it starts go there. For tests."""
    own = str(folder())
    tempfile.tempdir = own
    os.environ.update(TEMP=own, TMP=own, TMPDIR=own)


def sweep(root=None) -> None:
    """Remove the folders of programs that are gone. Never raises."""
    root = Path(root or Path(tempfile.gettempdir())/NAME)
    try:
        found = [p for p in root.iterdir() if p.name.startswith((OURS, COMMANDS)) and p != _own] if _is_ours(root) else []
    except OSError:
        return
    for p in found:
        try:
            of_commands = p.name.startswith(COMMANDS)
            if (time.time()-p.stat().st_mtime > (DAY_S if of_commands else STARTING_S) and _is_ours(p) and not _in_use(p)
                    and not (of_commands and _wanted(p, _homes()))):
                remove(p)
        except Exception:                       # the others still go
            continue


def remove(path) -> None:
    """The folder and what is in it, as far as possible. A link goes, never what it points to."""
    path, opened = str(path), False

    def open_up(_function, name, _error):
        """Windows deletes no read-only file, and git has many. Elsewhere only the folder counts, and a file may have a
        second name outside, so it stays as it is."""
        nonlocal opened
        for p in (os.path.dirname(name), name):
            try:
                about = os.lstat(p)
                link = stat.S_ISLNK(about.st_mode) or getattr(about, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                need = (stat.S_IRWXU if stat.S_ISDIR(about.st_mode) else stat.S_IWRITE if os.name == "nt" else 0)
                if p.startswith(path) and not link and about.st_mode & need != need:    # chmod would change what a link points to
                    os.chmod(p, stat.S_IMODE(about.st_mode) | need)
                    opened = True
            except OSError:
                pass
    for _ in range(50):                         # a shut folder inside a shut folder inside ...
        opened = False
        shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": open_up})
        if not opened:
            break


def hold(file) -> None:
    if os.name == "nt":
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _in_use(path) -> bool:
    try:
        with open(path/LOCK, "r+b") as file:
            hold(file)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


class Commands:
    """The temp folder for the commands of one piece of work: a review, an agent. Made with the first command.

    `stays`: its files may still be wanted afterwards, so they go a day after the last command. The first command
    after a long pause begins a new folder, so a DeskPilot that is never closed cleans up too."""

    def __init__(self, stays=False):
        self.stays, self._own, self._held, self._used, self._lock = stays, None, None, 0.0, threading.Lock()
        _all.add(self)

    def path(self) -> str:
        """For one command that starts now. "" if there is none to be had."""
        with self._lock:
            return self._path() or self._path()     # somebody may have taken the folder away: then a new one

    def _path(self) -> str:
        try:
            if self._own and self.stays and time.time()-self._used > PAUSE_S:
                os.utime(self._own)             # a day from now, also when the clock was wrong before
                self._let_go()
            if not self._own:
                root = Path(tempfile.gettempdir())/NAME
                self._own, self._held = _new(root, COMMANDS)
                if self.stays:
                    threading.Thread(target=sweep, args=(root,), daemon=True, name="dp-temp").start()
            home = self._own/"t"                # beside the lock: a command may empty its temp folder
            home.mkdir(exist_ok=True)
            os.utime(self._own)
            self._used = time.time()
            return str(home)
        except OSError:
            self._let_go()
            return ""

    def done(self, wait=False) -> None:
        """The work is over. Never raises."""
        with self._lock:
            own = self._let_go()
        if own and wait:
            _clear(own)
        elif own:
            threading.Thread(target=_clear, args=(own,), daemon=True, name="dp-temp").start()

    def _let_go(self):
        own, held, self._own, self._held = self._own, self._held, None, None
        if held:
            held.close()
        return own


_all = weakref.WeakSet()
everyone = Commands(stays=True)             # for whoever has none of their own: the main model


def _clear(own) -> None:
    for seconds in AGAIN_S:
        time.sleep(seconds)
        if not _wanted(own, _homes()):
            remove(own)
        if not own.exists():
            return


def _homes():
    """The temp folders of the programs that run now. None: nobody can tell."""
    try:
        import psutil
    except ImportError:
        return None
    homes = set()
    try:
        for p in psutil.process_iter():
            try:
                env = p.environ()
            except Exception:                   # another user's, or gone
                continue
            homes.update(env[k] for k in KEYS if env.get(k))
    except Exception:
        return None
    return {os.path.join(os.path.normcase(os.path.realpath(h)), "") for h in homes}


def _wanted(own, homes) -> bool:
    """A running program has it as its temp folder."""
    own = os.path.join(os.path.normcase(os.path.realpath(own)), "")
    return homes is None or any(h.startswith(own) for h in homes)


def _leave() -> None:
    """The program ends: the folders of its commands go, then its own. Never raises."""
    commands = []
    for c in list(_all):
        with c._lock:
            own = c._let_go()
        try:
            if own and not (c.stays and any((own/"t").iterdir())):
                commands.append(own)
        except OSError:
            continue
    homes = _homes() if commands else None
    for own in commands:
        try:
            if not _wanted(own, homes):
                remove(own)
        except Exception:
            continue
    if _held:
        _held.close()
    if _own:
        remove(_own)


atexit.register(_leave)
