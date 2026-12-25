"""One temp folder for each running program, for what is needed only while it runs. The app and its tests use it.

%TEMP%/dp-temp/<random>/ goes when the program ends. What a crash or a kill leaves behind goes at the next
start: a folder is in use for as long as its program holds the lock on the file in it.
"""
import atexit
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path


def name_for(user) -> str:
    """Short: Windows allows 260 characters for a whole path. On Linux all users share one temp folder."""
    return "dp-temp" if user is None else "dp-temp-%d" % user


NAME, LOCK, OURS = name_for(getattr(os, "getuid", lambda: None)()), "in-use", "run-"
STARTING_S = 60                 # younger folders are left alone: their program may not hold the lock yet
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
            atexit.register(_leave)
        return _own


def _new(root):
    """(a folder in the root, its lock)"""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _is_ours(root):
        raise OSError("not a folder of this user")
    own = Path(tempfile.mkdtemp(prefix=OURS, dir=root))
    held = None
    try:
        held = open(own/LOCK, "a+b")
        _hold(held)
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
        found = [p for p in root.iterdir() if p.name.startswith(OURS) and p != _own] if _is_ours(root) else []
    except OSError:
        return
    for p in found:
        try:
            if time.time()-p.stat().st_mtime > STARTING_S and _is_ours(p) and not _in_use(p):
                remove(p)
        except OSError:
            continue


def remove(path) -> None:
    """The folder and what is in it, as far as possible. A link goes, never what it points to."""
    def again(function, name, _error):
        try:
            if not os.path.islink(name):                                    # chmod would change what it points to
                os.chmod(name, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)     # git keeps its files read-only
            function(name)
        except OSError:
            pass
    shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": again})


def _hold(file) -> None:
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
            _hold(file)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _leave() -> None:
    if _held:
        _held.close()
    remove(_own)
