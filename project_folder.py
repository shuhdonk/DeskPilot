"""Where projects go when Settings -> File workspace is blank: Documents/DeskPilot, a folder people can find.

It used to be the program's own folder, where a reinstall can lose them. What is still there is copied once, all of it
or nothing; the old copy stays, so an older version and paths in old chats keep working. The chosen folder is kept in the
profile, and what was copied in the folder itself. Used by the app at its start and by the Linux installer
(`project_folder.py OLD_PROGRAM_FOLDER ...`)."""
import filecmp
import json
import os
import re
import shutil
import stat
import sys
import time
from pathlib import Path

NAME = "DeskPilot"
RECORD, INSIDE, UNFINISHED = "project_folder.json", ".deskpilot.json", ".deskpilot-copying"
KEPT = ("projects", "skills", "deskpilot_data", "MEMORY.md")     # what DeskPilot itself puts into its workspace
TRIES = 3


def linux_documents(home):
    """The desktop's own Documents folder, which can have a translated name. The home folder when there is none."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home/".config")
    try:
        found = re.search(r'^\s*XDG_DOCUMENTS_DIR="(.*)"', (config/"user-dirs.dirs").read_text("utf-8"), re.M)
    except (OSError, ValueError):
        found = None
    folder = Path(found[1].replace("$HOME", str(home))) if found else home/"Documents"
    return folder if folder.is_absolute() and folder.is_dir() else home


def windows_documents(home, folder):
    """Not a folder that OneDrive uploads: projects can hold keys, and nobody was asked."""
    clouds = [os.environ.get(k) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")]
    uploaded = any(c and folder.is_relative_to(c) for c in clouds)
    return folder if folder.is_dir() and not uploaded else home


def documents():
    home = Path.home()
    if os.name == "nt":
        import ctypes
        buffer = ctypes.create_unicode_buffer(260)
        failed = ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer)
        return home if failed or not buffer.value else windows_documents(home, Path(buffer.value))
    return linux_documents(home) if sys.platform != "darwin" else home/"Documents"


def choose(program):
    """Never the program's own folder, nor one that holds another copy of the program."""
    folder = documents()/NAME
    program = Path(program).resolve()
    if folder.exists() and (any((folder/n).exists() for n in ("web_main.py", "deskpilot.py", "DeskPilot.exe")) or any(p.samefile(folder) for p in (program, *program.parents))):
        return folder.with_name(NAME+" Projects")
    return folder


def _read(path):
    try:
        value = json.loads(path.read_text("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, value):
    part = path.with_name(path.name+".new")
    part.write_text(json.dumps(value), "utf-8")
    part.replace(path)


def _dict(value): return value if isinstance(value, dict) else {}


def _odd(path):
    """Links on Windows need a special right and can lead in a circle; pipes and sockets are no files at all."""
    if path.is_symlink():
        return os.name == "nt"
    return os.path.isjunction(path) if hasattr(os.path, "isjunction") and os.path.isjunction(path) else not (path.is_file() or path.is_dir())


def _copy(source, target, left):
    def skip(folder, names):
        odd = [n for n in names if _odd(Path(folder)/n)]
        left.extend(Path(folder)/n for n in odd)
        return odd
    if source.is_symlink():                                      # still to the same place, seen from its new one
        os.symlink(os.path.abspath(os.path.join(source.parent, os.readlink(source))), target)
    elif source.is_dir():
        shutil.copytree(source, target, symlinks=True, ignore=skip)
    else:
        shutil.copy2(source, target)


def _same(a, b):
    if a.is_symlink() or b.is_symlink():
        return a.is_symlink() and b.is_symlink() and os.path.realpath(a) == os.path.realpath(b)
    if a.is_dir() != b.is_dir():
        return False
    if a.is_file():
        return filecmp.cmp(a, b, shallow=False)
    names = sorted(p.name for p in a.iterdir())
    return names == sorted(p.name for p in b.iterdir()) and all(not _odd(a/n) and _same(a/n, b/n) for n in names)


def _second_name(target, program):
    base = target.with_name("%s-from-%s" % (target.name, re.sub(r"[^A-Za-z0-9._-]+", "-", program.name).strip("-.") or "old"))
    name, n = base, 2
    while os.path.lexists(name):
        name, n = base.with_name("%s-%d" % (base.name, n)), n+1
    return name


def has_work(program): return any((Path(program)/name).exists() for name in KEPT)


def _items(program):
    for source in (program/name for name in KEPT if os.path.lexists(program/name)):
        yield from sorted(source.iterdir()) if source.is_dir() and not source.is_symlink() and not _odd(source) else [source]


def bring_over(program, folder):
    """Copies everything or nothing, notes that in the folder, and never replaces anything. Returns what the person has to
    know."""
    began = time.time()
    stage, ready, twice, left = folder/UNFINISHED, [], [], []
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    moved = []
    try:
        for item in _items(program):
            target = folder/item.relative_to(program)
            if _odd(item):
                left.append(item)
                continue
            if os.path.lexists(target):
                if _same(item, target):
                    continue
                if item.parent.name != "projects" or not item.is_dir():
                    left.append(item)
                    continue
                target = _second_name(target, program)
                twice.append(target.name)
            part = stage/str(len(ready))
            _copy(item, part, left)
            ready.append((part, target))
        for part, target in ready:
            target.parent.mkdir(exist_ok=True)
            part.rename(target)
            moved.append((part, target))
        _note(folder, program, began)                            # without this note the copy does not count
    except BaseException:
        for part, target in reversed(moved):
            target.rename(part)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    words = "Your projects are now in %s. They were copied from %s, and the old ones are still there." % (folder, program) if ready else ""
    if twice:
        words += " Another version was there already, so these have a second name: %s." % ", ".join(twice)
    if left:
        names = [str(p.relative_to(program)) for p in left]
        words += " Not copied from %s, because it is a link or exists already: %s%s." % (
            program, ", ".join(names[:8]), " and %d more" % (len(names)-8) if len(names) > 8 else "")
    return words.strip()


def _note(folder, program, when): _write(folder/INSIDE, {"from": {**_dict(_read(folder/INSIDE).get("from")), str(program): when}})


def _changed(path, since, until):
    """Something in it is newer. A very large folder is not searched to its end: this runs at every start."""
    try:
        s = path.lstat()
        if stat.S_ISREG(s.st_mode):
            # ctime: a file with an old date that was put there later. A date in the future says nothing.
            return any(since < t <= time.time()+1 for t in (s.st_mtime, s.st_ctime))
        return stat.S_ISDIR(s.st_mode) and not _odd(path) and time.monotonic() < until and any(_changed(p, since, until) for p in path.iterdir())
    except OSError:
        return False


def newer_work(program, folder, since):
    """What an older version did in the old place after the copy: nobody would see it otherwise."""
    now, until = time.time(), time.monotonic()+1
    names = [str(p.relative_to(program)) for p in _items(program) if _changed(p, since, until)]
    if not names:
        return ""
    more = " There may be more: the folder is too large to look through all of it." if time.monotonic() >= until else ""
    try:
        _note(folder, program, now)
    except OSError:
        pass                                                     # then it is said again at the next start
    return "An older DeskPilot worked in %s after your projects were copied. Newer there: %s%s.%s DeskPilot now uses %s, so copy over what you still need." % (
        program, ", ".join(names[:8]), " and %d more" % (len(names)-8) if len(names) > 8 else "", more, folder)


def prepare(program, profile, copy=True):
    """(folder, words). The folder is None to stay with the old place: then not everything could be copied. The words
    are for the person, "" when there is nothing to say."""
    program, profile = Path(program).resolve(), Path(profile)
    record = _read(profile/RECORD)
    kept = record.get("folder")
    folder = Path(kept) if isinstance(kept, str) and kept else choose(program)
    if not copy or str(_read(profile/"deskpilot_settings.json").get("file_workspace") or "").strip():
        return folder, ""
    if kept and not folder.is_dir() and not folder.parent.is_dir():
        return folder, ("The folder with your projects cannot be reached: %s. Connect the drive it is on and start DeskPilot again, "
                        "or choose another folder in Settings > Files and safety > File workspace." % folder)
    failed = _dict(record.get("failed"))
    count = failed.get(str(program)) if isinstance(failed.get(str(program)), int) else 0
    words, used = "", bool(kept) or (folder/INSIDE).exists()      # a folder in use is never left for an old one
    try:
        folder.mkdir(exist_ok=True)
        when = _dict(_read(folder/INSIDE).get("from")).get(str(program))
        if has_work(program):
            if isinstance(when, (int, float)):
                words = newer_work(program, folder, when)
            elif count >= TRIES:
                return folder if used else None, ""
            else:
                words = bring_over(program, folder)
        if record != {"folder": str(folder)}:
            _remember(profile, {"folder": str(folder)})
        return folder, words
    except (OSError, shutil.Error) as e:
        why = e.strerror if isinstance(e, OSError) and e.strerror else "some files could not be read"
        _remember(profile, {**({"folder": kept} if kept else {}), "failed": {**failed, str(program): count+1}})
        words = "The projects in %s could not be copied to %s (%s). DeskPilot uses the ones in %s. " % (program, folder, why, folder if used else program)
        return folder if used else None, words + (
            "It tries again at the next start." if count+1 < TRIES else "Copy what you need yourself." if used else
            "To move them yourself, copy that folder's projects and choose the new place in Settings > Files and safety > File workspace.")


def _remember(profile, record):
    """Only which folder it is: without this note the next start finds the same one."""
    try:
        _write(profile/RECORD, record)
    except OSError:
        pass


def last_used(program):
    times = [0.0]
    for name in KEPT:
        top = Path(program)/name
        for p in [top, *top.glob("*"), *top.glob("*/*")]:
            try:
                times.append(p.stat().st_mtime)
            except OSError:
                pass
    return max(times)


def main(argv):
    import argparse
    import desktop_runtime
    p = argparse.ArgumentParser(description="Copy the projects of older DeskPilot folders to the project folder.")
    p.add_argument("old", type=Path, nargs="+")
    p.add_argument("--profile", type=Path, default=desktop_runtime.profile_root("DeskpilotWeb"))
    a = p.parse_args(argv)
    a.profile.mkdir(parents=True, exist_ok=True)
    good = True
    for old in sorted(filter(has_work, a.old), key=last_used, reverse=True):      # the one used last keeps its names
        folder, words = prepare(old, a.profile)
        good = good and folder is not None
        if words:
            print(words)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
