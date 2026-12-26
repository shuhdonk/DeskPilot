"""Plan one group of explicitly described lead shell calls.

Declarations describe effects the caller knows about. They are neither a shell
parser nor a security boundary. Permissions and launches stay with DeskPilot.
"""
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import stat
import threading
import time

import turns


MAX_GROUP = 12
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,63}")
_SERIAL = re.compile(
    r"(?i)\b(?:build_installer|build_linux|release_gate|verify_release|focused_tests)\.py\b|"
    r"\b(?:npm|pnpm|yarn|pip3?|uv|cargo|git|dotnet|cmake|make|msbuild|docker)(?:\.exe)?\s")
SCHEMA = {
    "type": "array", "minItems": 1, "maxItems": MAX_GROUP,
    "description": ("Lead only. Instead of command, send all independent foreground checks in ONE "
                    "commands array to overlap them. Give each a unique id and list ALL workspace-relative "
                    "inputs (reads) and outputs (writes), [] for none. locks are shared names like port:8000. "
                    "after lists earlier ids in this array that must succeed. Use ordinary command for "
                    "unknown effects, background work, installs, builds or shared environments."),
    "items": {
        "type": "object", "required": ["id", "command", "reads", "writes"], "additionalProperties": False,
        "properties": {"id": {"type": "string"}, "command": {"type": "string"},
                       "timeout": {"type": "integer"}, "python_inline": {"type": "boolean"}, **{
                           name: {"type": "array", "items": {"type": "string"}}
                           for name in ("reads", "writes", "locks", "after", "expected_files")}}}
}


def capacity(settings):
    try:
        return max(1, min(4, int(settings.get("parallel_commands", 2))))
    except (ValueError, TypeError, OverflowError):
        return 1


@dataclass
class Step:
    name: str
    args: dict
    reads: set
    writes: set
    locks: set
    needs: set
    prior: set = field(default_factory=set)
    serial: bool = False


@dataclass
class Result:
    text: str
    ok: bool = False
    moved: str = ""
    seconds: float = 0
    skipped: bool = False

    @classmethod
    def skip(cls, reason):
        return cls("ERROR: Not run. " + reason, skipped=True)


def _list(obj, key):
    values = obj.get(key, [])
    if (not isinstance(values, list) or len(values) > 24 or
            any(not isinstance(v, str) or not v.strip() or len(v) > 512 for v in values)):
        raise ValueError("Invalid list for " + key)
    return values


def _parts(raw):
    # Treat separators and case conservatively across platforms, including
    # Windows drives, UNC, device paths, environment variables, and streams.
    text = raw.replace("\\", "/")
    parts = tuple(p for p in text.split("/") if p not in ("", "."))
    if (text.startswith(("/", "~")) or re.search(r'[:*?"<>|%$\x00-\x1f]', text)
            or any(p.endswith((" ", ".")) or "~" in p for p in parts)):
        raise ValueError("Use literal workspace-relative paths without parent traversal")
    return parts


def _intersect(left, right):
    for x in left:
        for y in right:
            n = min(len(x), len(y))
            if x[:n] == y[:n]:
                return True
    return False


def parallel_paths(step, root):
    """Only overlap plain paths. Unknown aliases are a serial barrier."""
    try:
        if not root or str(root).startswith(("//", "\\\\")) or not Path(root).is_absolute():
            return False
        for parts in step.reads | step.writes:
            p = Path(root)
            for part in parts:
                p /= part
                try:
                    info = p.lstat()
                except FileNotFoundError:
                    break
                if (getattr(info, "st_file_attributes", 0) & 1024 or
                        not (stat.S_ISDIR(info.st_mode) or
                             stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
                    return False
        return True
    except (OSError, ValueError):
        return False


def plan(group):
    """The only permitted references point backwards. This also rules out cycles."""
    if not isinstance(group, list) or not group or len(group) > MAX_GROUP:
        raise ValueError(f"Use up to {MAX_GROUP} commands in one group")
    steps, seen, keys = [], set(), []
    spec = SCHEMA["items"]
    for meta in group:
        if (not isinstance(meta, dict) or set(meta) - spec["properties"].keys()
                or not set(spec["required"]) <= meta.keys()):
            raise ValueError("Each item needs id, command, reads and writes and only supported options")
        args = {k: meta[k] for k in ("command", "timeout", "python_inline", "expected_files") if k in meta}
        if (type(args.get("python_inline", False)) is not bool or type(args.get("timeout", 1)) is not int
                or len(_list(args, "expected_files")) > 12):
            raise ValueError("Invalid python_inline, timeout or expected_files")
        name = meta["id"]
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in seen:
            raise ValueError("Use distinct simple command ids")
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Missing command")
        after = set(_list(meta, "after"))
        if not after <= seen:
            raise ValueError("after must refer to earlier ids in the same commands array")
        locks = _list(meta, "locks")
        if any(not _NAME.fullmatch(x) for x in locks):
            raise ValueError("Invalid lock name")
        reads = {_parts(v) for v in _list(meta, "reads")}
        writes = {_parts(v) for v in _list(meta, "writes") + _list(args, "expected_files")}
        step = Step(name, args, reads, writes, {x.casefold() for x in locks}, after)
        compound = re.search(r"[\r\n&|<>]", command) or (os.name != "nt" and ";" in command)
        step.serial = bool(_SERIAL.search(command) or (compound and not args.get("python_inline")))
        r, w = ({tuple(p.casefold() for p in path) for path in paths}
                for paths in (reads, writes))
        for old, (old_r, old_w) in zip(steps, keys):
            # Compare queued steps too. A later reader may never jump a
            # waiting writer. Failed producers cannot feed stale files.
            if _intersect(old_w, r) or old.args["command"].strip() == command.strip():
                step.needs.add(old.name)
            if old.serial or step.serial or old.locks & step.locks or _intersect(w, old_r | old_w):
                step.prior.add(old.name)
        step.prior.update(step.needs)
        steps.append(step)
        keys.append((r, w))
        seen.add(name)
    return steps


def submit(handler, call, succeeded):
    """One daemon per active slot. No queue of unstarted authorized commands."""
    future = Future()

    def run():
        start = time.monotonic()
        try:
            text = str(handler())
            result = Result(text, succeeded(text), call.get("moved", ""))
        except BaseException as exc:
            result = Result("ERROR: Command failed: " + str(exc), moved=call.get("moved", ""))
        result.seconds = round(time.monotonic() - start, 1)
        future.set_result(result)

    threading.Thread(target=turns.carry(run), daemon=True, name="lead-command").start()
    return future


def run(steps, launch, width, interrupted, publish):
    """Start ready work on the lead thread. Never leave a started call unaccounted for."""
    waiting = list(steps)
    active, done = {}, {}
    exclusive = ""
    reason = ""
    last_view = None
    while waiting or active:
        for name, future in list(active.items()):
            if future.done():
                done[name] = future.result()
                del active[name]
                if done[name].moved:
                    reason = "A command moved to Activity. Reassess remaining work after its result."
        reason = reason or interrupted()
        for step in list(waiting):
            reason = reason or interrupted()
            if reason:
                done[step.name] = Result.skip(reason)
            elif exclusive in active or len(active) >= width() or (active and step.serial):
                break
            elif not step.prior <= done.keys():
                continue
            elif any(not done[key].ok for key in step.needs):
                bad = sorted(key for key in step.needs if not done[key].ok)
                done[step.name] = Result.skip("Prerequisite did not succeed: " + ", ".join(bad))
            else:
                try:
                    launched = launch(step, bool(active))
                except Exception as exc:
                    launched = Result.skip(str(exc))
                if launched is None:  # newly detected alias or a serial permission check
                    break
                if isinstance(launched, Future):
                    active[step.name] = launched
                    if step.serial:
                        exclusive = step.name
                else:
                    done[step.name] = launched
            waiting.remove(step)
            if step.serial and step.name in active:
                break
        view = [(s.name, "Running" if s.name in active else
                 "Waiting" if s.name not in done else "Background" if done[s.name].moved else
                 "Skipped" if done[s.name].skipped else "Passed" if done[s.name].ok else "Failed")
                for s in steps]
        if view != last_view:
            publish(view)
            last_view = view
        if active:
            wait(active.values(), timeout=.05, return_when=FIRST_COMPLETED)
    publish([])
    return [done[s.name] for s in steps]
