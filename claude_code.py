"""Claude Code as a reviewer or an adviser: the user's own `claude` program on this PC, run without a window.

DeskPilot only starts it, unchanged. The sign-in belongs to the program: DeskPilot never reads, stores, asks for or offers one. It
runs only on a Claude plan, so that nothing is billed besides, and gets nothing that could point it at a key or another service.
"""
from __future__ import annotations

from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time

PLACE = "claude-code"           # stands where a connection has its address
MODELS = ("opus", "sonnet")     # the program's own names for the latest of each
EFFORTS = ("low", "medium", "high")
SIGN_IN_S = 30                  # how long it may take to say whether it is signed in
RUNNING = set()                 # the programs that run now
OVER = threading.Event()        # DeskPilot closes: none starts any more
_STARTS = threading.Lock()
_KEPT = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH")      # where its files and its shell are
_START = dict(creationflags=0x08000000) if os.name == "nt" else dict(start_new_session=True)      # no window / a group of its own


class Refused(Exception):
    """It gave no answer, and why, in words for the user."""


class Stopped(Exception):
    """The user stopped it."""


def program():
    """The command that starts it, or []. The installer's folder counts too: a program that was open during the installation does
    not know the new PATH. A folder without a full path does not count, or a project could bring a `claude` of its own."""
    name = "claude.exe" if os.name == "nt" else "claude"
    for folder in [*os.environ.get("PATH", "").split(os.pathsep), str(Path.home() / ".local" / "bin")]:
        path = Path(folder.strip('"')) / name
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return [str(path)]
    return []


def _environment(env):
    return {k: v for k, v in env.items() if k.upper() in _KEPT or not k.upper().startswith(("ANTHROPIC", "CLAUDE"))}


def end_all(kill):
    """DeskPilot closes: end every one that runs. None starts after that."""
    with _STARTS:
        OVER.set()
        running = list(RUNNING)
    for p in running:
        kill(p)


def _go_on(stop):
    if OVER.is_set() or stop():
        raise Stopped


@contextmanager
def _started(args, env, stop, kill, hold, **more):
    """The program, for as long as it is needed. Afterwards it has ended, whatever happened."""
    with _STARTS:                                # so end_all either sees it, or it does not start
        _go_on(stop)
        p = subprocess.Popen(args, stdout=subprocess.PIPE, env=_environment(env), **more, **_START)
        RUNNING.add(p)
    let_go = hold(p)
    try:
        yield p
    finally:
        if p.poll() is None:
            kill(p)
            with suppress(subprocess.TimeoutExpired):
                p.wait(timeout=3)
        if let_go:
            let_go()
        RUNNING.discard(p)


def _sign_in(env, stop, kill, hold):
    """(what it says about its sign-in, "") or ({}, why it cannot be used)."""
    command = program()
    if not command:
        return {}, "Claude Code is not installed on this PC"
    said, until = [], time.monotonic() + SIGN_IN_S
    try:
        with _started([*command, "auth", "status"], env, stop, kill, hold, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as p:
            reads = threading.Thread(target=lambda: said.append(p.stdout.read()), daemon=True)
            reads.start()
            while reads.is_alive() and time.monotonic() < until:
                _go_on(stop)
                reads.join(.1)
            if said:
                with suppress(subprocess.TimeoutExpired):
                    p.wait(timeout=3)            # it has answered and is about to end
        _go_on(stop)
        said = json.loads(said[0].decode("utf-8", "replace"))
        signed = said.get("loggedIn"), said.get("authMethod")
    except (OSError, ValueError, AttributeError, IndexError):
        return {}, "Claude Code did not say whether it is signed in. Open a terminal and start claude to see why"
    if not signed[0]:
        return {}, "Claude Code is not signed in. Open a terminal, start claude and sign in with your Claude plan"
    if signed[1] != "claude.ai":
        return {}, "Claude Code is signed in to an account that is billed by use. DeskPilot uses it only with a Claude plan"
    return said, ""


def ready(env, stop=lambda: False, kill=lambda p: p.kill(), hold=lambda p: None):
    """Why it cannot be used, or ""."""
    return _sign_in(env, stop, kill, hold)[1]


def status(env):
    """(can it be used, a line for Settings). The line never names the account."""
    try:
        said, why = _sign_in(env, lambda: False, lambda p: p.kill(), lambda p: None)
    except Stopped:
        return False, ""
    kind = str(said.get("subscriptionType") or "").capitalize()
    return not why, why + "." if why else "Installed, and signed in with a Claude plan%s." % (" (%s)" % kind if kind.isalpha() else "")


def ask(prompt, *, system, folder, env, stop, form=None, tools=(), allowed=(), denied=(), folders=(), model="opus", effort="medium", turns=0, tokens=0,
        quiet=900, heard=lambda *a: None, kill=lambda p: p.kill(), hold=lambda p: None):
    """Ask it once, in `folder`, and wait. Returns dict(form, text, model, used, tok_in, tok_out). Raises Refused or Stopped.

    `form` is the JSON schema of the answer. `tools` are all that it has. `allowed` and `denied` are its rules for the commands
    among them.
    It opens files only in `folder` and `folders`. `heard(what, value)` follows it: "thinking" and "writing" with characters,
    "run", "done" and "failed" with a tool. `kill` has to end what it started, too. `hold` gets the program when it has started and
    returns what to call when it has ended, or None."""
    why = ready(env, stop, kill, hold)
    if why:
        raise Refused(why)
    args = [*program(), "-p", "--output-format", "stream-json", "--verbose", "--model", model, "--effort", effort,
            # nobody's settings, instructions, hooks or servers, neither the user's nor the project's, and nobody to ask
            "--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence", "--permission-mode", "dontAsk", "--permission-prompts",
            "none", "--tools", ",".join(tools)]
    if form:
        args += ["--json-schema", json.dumps(form), "--append-system-prompt", system]
    else:
        args += ["--system-prompt", system]
    args += (["--max-turns", str(turns)] if turns else []) + (["--allowedTools", *allowed] if allowed else [])
    args += ["--disallowedTools", *denied] if denied else []
    args += ["--add-dir", *folders] if folders else []
    try:
        with _started(args, env, stop, kill, hold, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder) as p:
            lines, errors = queue.Queue(), []

            def feed():
                try:
                    with p.stdin:
                        p.stdin.write(prompt.encode("utf-8", "replace"))
                except OSError:
                    pass                         # it ended before it had read everything, and says why

            def read(pipe, put):
                with pipe:
                    for line in pipe:
                        put(line)
                put(b"")

            for work in ((feed,), (read, p.stdout, lines.put), (read, p.stderr, errors.append)):
                threading.Thread(target=work[0], args=work[1:], daemon=True).start()
            got = _follow(p, lines, errors, stop, heard, turns, tokens, quiet)
            with suppress(subprocess.TimeoutExpired):
                p.wait(timeout=3)                # it has answered and is about to end
            return got
    except OSError as e:
        raise Refused("Claude Code could not be started: %s" % e) from None
    except (KeyError, ValueError, AttributeError, TypeError):
        raise Refused("Claude Code said something that DeskPilot cannot read. One of the two may need an update") from None


def _reason(text):
    """Its own words for the report. They can name the account, and that is nobody's business."""
    return re.sub(r"[^\s@<>()]+@[^\s@<>():]+", "(account)", text)[:300]


def _follow(p, lines, errors, stop, heard, turns, tokens, quiet):
    names, spent, model, used, last = {}, {}, "", 0, time.monotonic()
    while True:
        _go_on(stop)
        try:
            line = lines.get(timeout=.2)
        except queue.Empty:
            if time.monotonic() - last > quiet:
                raise Refused("Claude Code said nothing for %s" % ("%d minutes" % (quiet // 60) if quiet >= 120 else "%d seconds" % quiet)) from None
            continue
        last = time.monotonic()
        if not line:
            with suppress(subprocess.TimeoutExpired):
                p.wait(timeout=3)                # its output is closed, so no answer can come any more
            _go_on(stop)
            said = b"".join(errors).decode("utf-8", "replace").strip().splitlines()
            raise Refused("Claude Code ended without an answer" + (": " + _reason(said[0]) if said else ""))
        try:
            event = json.loads(line)
            kind, content = event.get("type"), (event.get("message") or {}).get("content")
        except (ValueError, AttributeError):
            continue
        if kind == "system" and event.get("subtype") == "init":
            model = str(event.get("model") or "")
            if event.get("apiKeySource", "none") != "none":
                raise Refused("Claude Code wanted to use an API key, which is billed separately. It was stopped")
        elif kind == "system" and event.get("subtype") == "thinking_tokens":
            heard("thinking", 4 * int(event.get("estimated_tokens") or 0))
        elif kind == "assistant":
            usage = event["message"].get("usage") or {}
            spent[event["message"].get("id")] = _read(usage) + int(usage.get("output_tokens") or 0)
            for part in content if isinstance(content, list) else ():
                if part.get("type") == "tool_use":
                    names[part.get("id")] = part.get("name")
                    used += 1
                    heard("run", part.get("name"))
                elif part.get("type") == "text":
                    heard("writing", len(part.get("text") or ""))
            if tokens and sum(spent.values()) >= tokens:
                raise Refused("Claude Code reached the token limit that is set for a review")
        elif kind == "user":
            for part in content if isinstance(content, list) else ():
                if part.get("type") == "tool_result":
                    heard("failed" if part.get("is_error") else "done", names.get(part.get("tool_use_id")))
        elif kind == "result":
            return _answer(event, model, used, turns)


def _read(usage):
    return sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


def _answer(event, model, used, turns):
    if event.get("subtype") == "error_max_turns":
        raise Refused("Claude Code used all its %d steps without handing in an answer" % turns)
    text = str(event.get("result") or "")
    if event.get("is_error") or event.get("subtype") != "success":
        errors = event.get("errors")
        raise Refused(_reason(text or " ".join(map(str, errors if isinstance(errors, list) else [])) or str(event.get("subtype"))))
    usage = event.get("usage") or {}
    return dict(form=event.get("structured_output"), text=text, model=model, used=used, tok_in=_read(usage), cached=int(
        usage.get("cache_read_input_tokens") or 0), tok_out=int(usage.get("output_tokens") or 0))
