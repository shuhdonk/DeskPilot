"""Shared desktop paths, content-free diagnostics and manual release checks."""
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.request
import webbrowser

RELEASES = "https://github.com/shuhdonk/DeskPilot/releases"
LATEST = "https://api.github.com/repos/shuhdonk/DeskPilot/releases/latest"
log = logging.getLogger("deskpilot.events")
log.propagate = False
log.addHandler(logging.NullHandler())
log.setLevel(logging.INFO)
lock = threading.Lock()
started = time.monotonic()


def profile_root(name):
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / name
    legacy = Path.home() / name
    if legacy.exists():
        return legacy
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / name
    if os.name == "nt":
        return legacy
    base = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (base if base.is_absolute() else Path.home()/".local/share") / name


def configure(root):
    with lock:
        for handler in list(log.handlers):
            if isinstance(handler, RotatingFileHandler):
                log.removeHandler(handler)
                handler.close()
        try:
            folder = Path(root) / "logs"
            folder.mkdir(exist_ok=True, parents=True)
            handler = RotatingFileHandler(folder/"desktop.log", maxBytes=524288,
                                          backupCount=3, encoding="utf8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            log.addHandler(handler)
        except OSError:
            pass


def event(name, error=None, **metrics):
    # Only internal event codes, exception types and numeric counters are recorded.
    values = " ".join(f"{k}={v}" for k,v in metrics.items() if type(v) in (int,float))
    if error is not None:
        log.error("%s %s %s",name,type(error).__name__,values)
    else:
        log.info("%s %s",name,values)


def failure(name, error, words="", **metrics):
    """Why a message failed. `words` must be DeskPilot's own fixed text, never a server's or a user's."""
    kind = "" if error is None else type(error).__name__
    cause = str(getattr(error, "cause", "") or "")
    kind += "(%s)" % cause if re.fullmatch(r"\w{1,60}", cause) else ""
    status = getattr(error, "status_code", None)
    if type(status) is int:
        metrics["status"] = status
    log.error("%s %s %s %s", name, kind, " ".join(f"{k}={v}" for k,v in metrics.items() if type(v) in (int,float)),
              " ".join(str(words).split())[:200])


def request(who, model, tries, seconds, characters, ending, error=None, arrived=None):
    """One line for every request to a model. Only a fixed word for who asked and how it ended, numbers, the kind
    of error and the model's name without its folders. Never text, file names or keys. `arrived` counts what came: pieces,
    characters of each kind, the longest time in seconds without any, and the names of fields that DeskPilot does not know."""
    name = re.sub(r"[^\w.:@+-]", "_", re.split(r"[\\/]", str(model or "").rstrip("\\/"))[-1])[:80]
    status = getattr(error, "status_code", None)
    kind = "" if error is None else " error=%s%s%s" % (
        type(error).__name__, "(%s)" % error.cause if re.fullmatch(r"\w{1,60}", str(getattr(error, "cause", "") or "")) else "",
        " status=%d" % status if type(status) is int else "")
    more = "" if arrived is None else " pieces=%(pieces)d text=%(text)d thinking=%(thinking)d tool=%(tool)d silent=%(silent)d" % arrived
    unknown = sorted(n for n in (arrived or {}).get("unknown", ()) if re.fullmatch(r"\w{1,40}", str(n)))[:5]
    log.info("model.request who=%s model=%s try=%d seconds=%.1f characters=%d ending=%s%s%s%s",
             who, name, tries, seconds, characters, ending, kind, more, " unknown=" + ",".join(unknown) if unknown else "")


def history():
    for handler in log.handlers:
        if isinstance(handler, RotatingFileHandler):
            try:
                path = Path(handler.baseFilename)
                return dict(path=str(path), entries=path.read_text("utf8").splitlines()[-60:])
            except OSError:
                pass
    return dict(path="", entries=[])


def check(version):
    """No background polling, model calls, downloaded code or remote links."""
    def parse(v):
        if not re.fullmatch(r"[vV]?\d{1,6}\.\d{1,6}\.\d{1,6}", v):
            raise ValueError("Unknown release version")
        return tuple(map(int,v.lstrip("vV").split(".")))
    try:
        req = urllib.request.Request(LATEST, headers={"User-Agent":"DeskPilot-update-check",
                                                     "Accept":"application/vnd.github+json"})
        with urllib.request.urlopen(req,timeout=8) as response:
            release=json.loads(response.read(1048576))
        tag=release["tag_name"]
        if release.get("draft") or release.get("prerelease"):
            raise ValueError("No stable release")
        newest, current = parse(tag), parse(version)
        event("updates.checked")
        return dict(latest=tag.lstrip("vV"),newer=newest>current,
                    message="Update available" if newest>current else "No newer stable release")
    except Exception as exc:
        event("updates.unavailable",exc)
        return dict(message="Could not check GitHub releases. Try again later or open the releases page.")


def info(action, version, store):
    if action=="check":
        return check(version)
    if action=="releases":
        return dict(opened=bool(webbrowser.open(RELEASES)))
    if action!="status":
        return dict(error="Unknown action")
    return dict(history(), version=version, database=str(store.db) if store else "",
                pending=bool(store and store.revision!=store.mirrored),
                errorType=store.error if store else "", count=store.count if store else 0)
