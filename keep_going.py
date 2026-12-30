"""Keep going: a chat works on its project without the user, for as long as they have said.

One rule decides, `next_move`: while it is on and nothing works in the chat, the next step of its checklist starts. It looks at
how things are and not at what happened, so it makes no difference why the last turn ended. The checklist belongs to the model.
When no step is open, the model compares the project with its goal (`LOOK`). When that adds nothing, a reviewer does the same
("check"), and only when nothing comes of that either it is finished.
Nothing here knows a window, a clock or a model. The app collects the facts, does what the rule says, and saves the run in the
chat as `keep_going`."""
import os
import re

# DeskPilot's own messages begin with these
MARK, CLOSING, REPORT = "[Keep going: next step]", "[Keep going: the time is over]", "[Keep going: report]"
LOOK = "Check what is still missing"     # the step when no other one is open. It is not on the checklist
HOURS, MOST = 4, 168                    # how long new steps may start, unless the user says something else, and the longest time
TRIES = 3                               # so many starts in a row without progress
DRY = 15                                # so many steps in a row that did nothing: ticking off own steps is no progress forever
SHOWN = 10                              # so many steps are named in a message
FILES = 10                              # for so many starts of the same step, what it has changed or ticked off counts as progress
WAKES = 20                              # so many times in a row news may wake the model without progress
PAUSES = 60, 300, 900, 1800             # seconds after a failed request, the last one again and again
ANSWER_S = 300                          # how long a question waits for the user
CHECKS = 3                              # so many times in one run a reviewer compares the project with its goal
CLOSE_S = 600                           # how long after the time a command is waited for, so that its result is not lost
KINDS = "work", "review", "team", "command", "other"           # what the time goes into
SAVED = dict(state=str, why=str, at=str, error=str, circle=str, after=str, before=list, asks=dict, work=dict, changed=bool, acted=bool,
             ticked=bool, counts=bool, owed=bool, blocked=bool, looked=bool, told=bool, dry=int, hours=(int, float), since=(int, float), spent=(int, float), retry=(int, float), idle=int, same=int,
             closed=int, fails=int, wakes=int)
WHY = {"done": "the model sees nothing left to do", "needs": "everything that is left needs you", "time": "the time that you set is over",
       "stuck": "there was no progress any more", "dry": "the last %d steps changed no file and ran no command" % DRY, "blocked": "it needs you", "you": "you paused it",
       "stop": "you pressed Stop", "closed": "DeskPilot was closed"}


def key(text):
    """The same for two spellings of a step."""
    return re.sub(r"^(?:[-*]|\d+[.)])\s+|[\s.:;]+$", "", " ".join(str(text or "").split())).casefold()


def new(todos, hours, now, old=None):
    """`todos`: the checklist as it is now. What is done on it was not done by this run. `old`: the last run of this chat. What still
    needs the user is taken over from it."""
    asks = {t["text"]: old["asks"][t["text"]] for t in todos if not t["done"] and t["text"] in old["asks"]} if old else {}
    return dict(state="on", why="", before=[key(t["text"]) for t in todos if t["done"]], asks=asks, work={}, hours=hours, since=now, spent=0,
                at="", same=0, closed=0, changed=False, acted=False, ticked=False, counts=False, idle=0, dry=0, wakes=0, owed=False, fails=0, retry=0, error="", circle="",
                blocked=False, after="", looked=False, told=False, times={}, phase=["other", now], found={}, rounds=[],
                closing=False, checks=0, checked=0, check="")


def of(chat):
    """The run of this chat, or None. What is saved can be damaged or from another version."""
    run = (chat or {}).get("keep_going")
    good = isinstance(run, dict) and all(isinstance(run.get(k), kind) for k, kind in SAVED.items())
    return run if good and run["state"] in ("on", "paused", "ended") and all(isinstance(x, str) for x in [*run["before"], *run["asks"].values()]) \
        and all(isinstance(w, dict) and isinstance(w.get("files"), list) and isinstance(w.get("reviews"), int)
                and isinstance(w.get("left"), str) and isinstance(w.get("gap"), str) and isinstance(w.get("waits", []), list) for w in run["work"].values()) else None


# -- the list --------------------------------------------------------------------------------------------------------------

def state_of(run, todos):
    """[(step, "done", "aside" or "open")] of the checklist. `aside`: it needs the user."""
    return [(t["text"], "done" if t["done"] else "aside" if t["text"] in run["asks"] else "open") for t in todos if key(t["text"]) != key(LOOK)]


def _numbered(text, taken):
    """This step, with a number if there is one with the same words. A step is known by its words."""
    n, name = 1, text
    while key(name) in taken:
        n += 1
        name = "%s (%d)" % (re.sub(r"[\s.:;]+$", "", text), n)
    return name


def distinct(todos):
    """The checklist as it can be worked on."""
    out = []
    for t in todos:
        if key(t["text"]) not in ("", key(LOOK)):
            out.append(dict(t, text=_numbered(t["text"], {key(x["text"]) for x in out})))
    return out


def aside(run, step, question):
    """This step needs the user."""
    old = run["asks"].get(step)
    run["asks"][step] = (old + " / " if old and question not in old else "") + question[:500] if question not in (old or "") else old


def merge(run, items, before=(), most=200):
    """The checklist after the model has sent `items`. It may send only what changes: a step that it leaves out stays, and only
    drop=true removes an open one. New steps right behind a dropped one take its place. Returns the list, the open steps that it did
    not send, and the new ones that had no room."""
    old = {key(t["text"]): t for t in distinct(before)}
    again = {key(x["text"]): n for n, x in enumerate(items) if not x.get("drop")}
    items = [x for n, x in enumerate(items) if not x.get("drop") or again.get(key(x["text"]), -1) < n]      # dropped and sent again: moved
    out, seen = [], set()
    for item in items:
        k = key(item["text"])
        if not k or k == key(LOOK):                                             # a look is no step, also when the model ticks it off
            continue
        new = item["text"]
        if k in seen:
            new = _numbered(new, seen)
            if k in old and key(new) not in old:                                # the same step twice
                continue
            k = key(new)
        seen.add(k)
        was = old.get(k) or {}
        text = was.get("text") or new
        if item.get("drop") and not was.get("done"):
            run["asks"].pop(text, None)
            if was:
                out.append(dict(text=text, done=False, drop=True))              # until the others have found their place
            continue
        out.append(dict(text=text, done=bool(item.get("done") or item.get("drop"))))
        if item.get("done"):
            run["ticked"] = run["ticked"] or not was.get("done")
            run["asks"].pop(text, None)
            continue
        asks = str(item.get("needs_user") or "").strip()[:500]
        if item.get("answered") is True and asks in ("", run["asks"].get(text)):       # True and no less: some models fill in every field
            run["asks"].pop(text, None)
        elif asks:
            run["asks"][text] = asks                                            # the model's last word on it
    kept, at = [], 0
    for k, was in old.items():
        if k in seen:
            at = next(i for i, x in enumerate(out) if x["text"] == was["text"]) + 1
            while out[at - 1].get("drop") is not None and at < len(out) and key(out[at]["text"]) not in old:
                out[at]["drop"] = False                                         # one of the new ones in its place
                at += 1
        else:
            out.insert(at, dict(text=was["text"], done=was["done"]))
            at += 1
            if not was["done"]:
                kept.append(was["text"])
    out = [dict(text=x["text"], done=x["done"]) for x in out if not x.get("drop")]
    while len(out) > most and any(x["done"] for x in out):
        del out[next(i for i, x in enumerate(out) if x["done"])]
        run["closed"] = max(0, run["closed"] - 1)
    cut = []
    for i in range(len(out) - 1, -1, -1):
        if len(out) > most and key(out[i]["text"]) not in old:
            cut.insert(0, out.pop(i)["text"])
    return out, kept, cut


# -- the rule --------------------------------------------------------------------------------------------------------------

def worked(run, now):
    """Seconds that it was on."""
    return run["spent"] + (max(0, now - run["since"]) if run["state"] == "on" else 0)


def _idle(run, closed, left):
    """How many starts in a row have brought nothing, the last one included."""
    if not run["counts"] or run["at"] == LOOK and left:                         # the look has found something to do
        return run["idle"]
    return 0 if closed > run["closed"] or run["changed"] and run["same"] <= FILES else run["idle"] + 1


def _dry(run):
    """How many steps in a row have changed no file and run no command."""
    return run["dry"] if not run["counts"] or run["at"] == LOOK else 0 if run["changed"] or run["acted"] else run["dry"] + 1


def _seen(run):
    """The last look has found nothing. If it has done something itself, it has not seen the project as it is now, and another one
    follows, but not forever: a model can record its checks each time, and files alone can be its notes."""
    return run["looked"] and run["same"] >= (FILES if run["ticked"] else TRIES if run["changed"] else 0)


def _whole(value):
    return value if isinstance(value, int) else 0


def _unchecked(run, steps):
    """This run has finished something since a reviewer has last compared the project with its goal."""
    return _whole(run.get("checks")) < CHECKS and len(_done(run, steps)) > _whole(run.get("checked"))


def over(run, now):
    """The time is over."""
    return bool(run["hours"]) and worked(run, now) >= run["hours"] * 3600


def next_move(run, todos, now, turn=False, news=False, others="", typing=False, stopped=False):
    """What to do now: (move, about). `turn`: the model works. `news`: something waits to be told to it, such as findings.
    `others`: who else works in this chat, "review", "team" or "command". `stopped`: the user pressed Stop."""
    if run["state"] != "on":
        return "wait", ""
    if stopped:
        return "pause", "stop"
    if turn:
        return "wait", "turn"
    last = "blocked" if run["blocked"] else "time" if over(run, now) else ""
    if last:
        if others == "review":                                                      # what it finds belongs in the report
            return "wait", others
        if last == "time" and not run.get("closing"):
            if others and worked(run, now) < run["hours"] * 3600 + CLOSE_S:         # there is one closing turn, for all of it
                return "wait", others
            if news:
                return ("wait", "typing") if typing else ("close", "")
        return "end", last
    if news and not run["owed"]:
        return ("end", "stuck") if run["wakes"] >= WAKES else ("wait", "typing") if typing else ("news", "")
    if others:
        return "wait", others
    steps = state_of(run, todos)
    left = [s for s, state in steps if state == "open"]
    # a step whose last turn broke off is not over, ticked off or not, unless the model has dropped it
    owed = run["owed"] and (run["at"] == LOOK or any(s == run["at"] for s, _ in steps))
    step = run["at"] if owed else left[0] if left else "" if _seen(run) else LOOK
    if not step and _unchecked(run, steps):
        return "check", ""
    if not step:
        return "end", "needs" if any(state == "aside" for _, state in steps) else "done"
    if _idle(run, len(steps) - len(left), left) >= TRIES:
        return "end", "stuck"
    if _dry(run) >= DRY:
        return "end", "dry"
    if now < run["retry"]:
        return "wait", "server"
    return ("wait", "typing") if typing else ("start", step)


# -- what happens to it ----------------------------------------------------------------------------------------------------

def started(run, todos, step):
    """A turn begins with this step. Until `turn_over` it is owed."""
    states = [state for _, state in state_of(run, todos)]
    left, closed = states.count("open"), len(states) - states.count("open")
    run.update(idle=_idle(run, closed, left), dry=_dry(run), wakes=0 if closed > run["closed"] else run["wakes"], closed=max(closed, run["closed"]),
               changed=False, acted=False, ticked=False, counts=True, owed=True, same=run["same"] + 1 if step == run["at"] else 1, at=step, looked=False)
    _work(run)


def closing(run):
    """The one turn after the time begins. It takes in what has arrived, and the step at hand is no further than it was."""
    run.update(closing=True, told=True)


def checking(run, todos):
    """A reviewer compares the project with its goal, as it is now."""
    run.update(checks=_whole(run.get("checks")) + 1, checked=len(_done(run, state_of(run, todos))), check="it did not finish")


def checked(run, words):
    """What came of it, for the report. The findings themselves reach the model as news."""
    run["check"] = str(words)


def woken(run):
    """A turn begins with news."""
    run.update(wakes=run["wakes"] + 1, owed=True)


def turn_over(run, own=True, circle=""):
    """The model has ended its turn itself, or something else has: a limit, or DeskPilot, because it did the same again and again.
    `circle`: what the model is told about that. A turn that failed, was stopped or was cut off by the end of DeskPilot never gets here.
    `own`: it was there to work on, see `starts`. An answer to the user does not finish what is owed."""
    run.update(looked=run["looked"] or run["owed"] and own and run["at"] == LOOK and not circle, owed=run["owed"] and not own, fails=0, retry=0, error="", circle=circle)


def failed(run, words, owner, now):
    """A request failed. `owner`: only the user can change that, such as a usage limit."""
    pause = PAUSES[min(run["fails"], len(PAUSES) - 1)]
    run.update(owed=True, fails=run["fails"] + 1, retry=now + pause, error=str(words)[:300], blocked=bool(owner), counts=False)


def said(run):
    """The user wrote something. That can be the help that was missing. Whether it answers what a step waits for is for the model to
    say, see `waiting`."""
    run.update(idle=0, dry=0, wakes=0, closed=0, counts=False, looked=False)


def _phase(run):
    """[what goes on, since when]. ["", 0] for a run of an older version."""
    was = run.get("phase")
    return was if isinstance(was, list) and len(was) == 2 and was[0] in KINDS and _number(was[1]) else ["", 0]


def _phase_over(run, now):
    was, times = _phase(run), run.get("times")
    if was[0]:
        times = {k: v for k, v in times.items() if _number(v)} if isinstance(times, dict) else {}
        times[was[0]] = times.get(was[0], 0) + max(0, now - was[1])
        run["times"] = times


def phase(run, kind, now):
    """What goes on from now on: "work" (the model), "review", "team", "command" or anything else. For the report."""
    kind = kind if kind in KINDS else "other"
    if run["state"] == "on" and _phase(run)[0] != kind:
        _phase_over(run, now)
        run["phase"] = [kind, now]


def pause(run, why, now):
    _phase_over(run, now)
    run.update(phase=["", now], spent=worked(run, now), state="ended" if why == "done" else "paused", why=why)


end = pause


def go_on(run, now):
    said(run)
    run["phase"] = ["other", now]
    if run["why"] == "time":                     # a new time is a new count
        run.update(times={}, found={}, rounds=[])
    run.update(state="on", fails=0, retry=0, error="", since=now, spent=0 if run["why"] == "time" else run["spent"], why="", blocked=False, circle="", told=False,
               closing=False, checks=0, checked=0, check="")


def extend(run, hours, now):
    """More time, counted from now if the time is over already. False if there cannot be more."""
    more = min(max(run["hours"], worked(run, now) / 3600) + hours, MOST)
    if not run["hours"] or more <= run["hours"]:
        return False
    run.update(hours=more, told=False, closing=False)
    return True


def last_call(run, now):
    """What a model at work is told when the time is over, or "". `told` keeps it at once."""
    return "[DeskPilot] The time that the user has set is over. Finish what you are in the middle of, so that the project works, and do not " \
        "begin anything new. Tick off only what is finished and tested, put what is left on the list, and end your turn." \
        if run["state"] == "on" and not run["told"] and over(run, now) else ""


def _asked(run, steps):
    return ["- %s: %s" % (_flat(s), _flat(run["asks"][s])[:300]) for s in steps[:SHOWN]] + (["- and %d more" % (len(steps) - SHOWN)] if len(steps) > SHOWN else [])


_CLEAR = 'If the user has answered or done what one of them waits for, open it again: send that step with answered=true in todo_write. '


def waiting(run, todos):
    """What the model is told together with a message of the user, or "": the steps that need the user, and what it asked."""
    steps = [s for s, state in state_of(run, todos) if state == "aside"] if run and run["state"] != "ended" else []
    return "\n".join(["[DeskPilot] These steps of your list wait for the user:", *_asked(run, steps), _CLEAR + "The others stay set aside."]) if steps else ""


def told(run, hours):
    """The model knows that these hours are over. There can be more by now."""
    run["told"] = run["told"] or run["hours"] == hours


def moved(run, chat):
    """It goes on in another chat while a turn of this old one still works. Nothing reviews what that turn does."""
    run["after"] = chat
    if run["at"]:
        _work(run)["gap"] = "the last changes in the old chat were not reviewed"


def _work(run):
    return run["work"].setdefault(run["at"], dict(files=[], reviews=0, left="", gap=""))


def worked_on(run, files):
    if files and run["at"]:
        work = _work(run)
        work["files"] = sorted({*work["files"], *map(str, files)})[:500]
        run.update(changed=True, wakes=0)


def acted(run):
    """The model has run a command or used another tool that can change something."""
    run["acted"] = True


UNREVIEWED, BROKE = "the last changes were not reviewed", "its last turn broke off"


def waits(run, folder):
    """The last changes of the current step wait in this folder for the next review, whichever step that belongs to."""
    if run["at"]:
        work = _work(run)
        work.update(waits=[*work.get("waits", ()), str(folder)], left="")


def covered(run, folders, left=""):
    """What waited in these folders was reviewed, or is not there any more. `left`: what that review has left open."""
    for work in run["work"].values():
        rest = [x for x in work.get("waits", ()) if x not in folders]
        if rest != work.get("waits", rest):
            work.update(waits=rest, left=left or work["left"])


def by_hand(run, step, files, left=""):
    """A review that the user started has seen the last changes, made for this step in these files. It counts if the step changed nothing else."""
    same, work = lambda names: {os.path.normcase(os.path.normpath(f)) for f in names}, run["work"].get(step)
    if work and work["files"] and same(work["files"]) <= same(files):
        work["left"] = left


def reviewed(run, left="", count=1, found=(), took=0, covers=()):
    """A review of the current step is over. `left`: what is not settled by it. `found`: (reviewer, its findings), `took`: seconds.
    `covers`: the folders whose waiting changes it has taken along."""
    covered(run, covers)
    if count:
        run["rounds"] = [*_numbers(run.get("rounds")), took]
        run["found"] = have = {k: _numbers(v) for k, v in run["found"].items()} if isinstance(run.get("found"), dict) else {}
        for name, findings in found:
            was = have.get(name) or []
            have[name] = [n + sum(f["severity"] == s or s == "nit" and f["severity"] not in ("bug", "risk") for f in findings)
                          for n, s in zip(was if len(was) == 3 else (0, 0, 0), ("bug", "risk", "nit"))]
    if run["at"]:
        work = _work(run)
        work.update(reviews=work["reviews"] + count, left=left)


# -- words -----------------------------------------------------------------------------------------------------------------

def span(seconds):
    h, m = divmod(int(seconds) // 60, 60)
    return " ".join(x for x in (h and "%d h" % h, m and "%d min" % m) if x) or "less than a minute"


def _number(x):
    return isinstance(x, (int, float)) and abs(x) < 1e15          # not infinite and not nan


def _numbers(value):
    return [x for x in value if _number(x)] if isinstance(value, list) else []


def _many(n, one):
    return "%d %s%s" % (n, one, "s" * (n != 1))


def spent_on(run):
    """Where the time went and what the reviewers have found, as lines for the report."""
    times = {k: v for k, v in (run.get("times") or {}).items() if _number(v)} if isinstance(run.get("times"), dict) else {}
    rows = [("working", times.get("work", 0)), ("waiting for reviews", times.get("review", 0)),
            ("waiting for agents or commands", times.get("team", 0) + times.get("command", 0)), ("other", times.get("other", 0))]
    rows, rounds = ["%s %s" % (span(s), what) for what, s in rows if s >= 60], _numbers(run.get("rounds"))
    lines = ["Time: %s." % ", ".join(rows)] if rows else []
    if run.get("check") and isinstance(run["check"], str):
        n = _whole(run.get("checks"))
        lines.append("Check%s of the whole project against its goal: %s%s." % ("s" * (n > 1), "%d, the last one: " % n if n > 1 else "", run["check"]))
    if rounds:
        words = "Reviews: %d, %s on average, the longest %s." % (len(rounds), span(sum(rounds) / len(rounds)), span(max(rounds))) if len(rounds) > 1 \
            else "Reviews: 1, it took %s." % span(rounds[0])
        for name, counts in (run["found"].items() if isinstance(run.get("found"), dict) else ()):
            counts = [_many(int(n), one) for n, one in zip(_numbers(counts), ("bug", "risk", "small point")) if n]
            words += " Found by %s: %s." % (name.removeprefix("Reviewer-"), ", ".join(counts) or "nothing")
        lines.append(words)
    return lines


def _flat(text):
    return " ".join(str(text).split())


def names(steps):
    return "; ".join(map(_flat, steps[:SHOWN])) + (" (and %d more)" % (len(steps) - SHOWN) if len(steps) > SHOWN else "")


def message(run, todos, step, now, broke=False):
    """What the model gets when a step starts. All that it has to know is in it, so a compacted chat has it too. `broke`: its last
    turn broke off."""
    states = state_of(run, todos)
    after, asks = [s for s, state in states if state == "open" and s != step], [s for s, state in states if state == "aside"]
    left = run["hours"] and " (about %s left)" % span(max(0, run["hours"] * 3600 - worked(run, now))) or ""
    lines = [MARK, "The user is away. You work on your own until the project is finished or the time is over%s. The goal is what the user "
             "asked for in this chat, together with the project's own plans, such as a roadmap, a to-do file or a scope of work." % left, "",
             "Work on this step now: " + _flat(step)]
    if broke:
        lines.append("Your last turn broke off%s. First finish what it was about, such as the findings of a review, even if the step is "
                     "ticked off. Look at what is already done before you repeat anything." % (run["error"] and " (%s)" % _flat(run["error"]).rstrip(".")))
    elif run["circle"]:
        lines.append(_flat(run["circle"]))
    elif run["idle"]:
        lines.append("The last start changed nothing. Try another way, or set the step aside if it needs the user.")
    lines += [name + names(steps) for name, steps in (("Next on your list: ", after), ("Needs the user: ", asks)) if steps]
    lines.append("")
    if step == LOOK:
        lines += [
            "- No step is open on your list. Compare the project as it is now with its goal. Look at the files and the plans, not only at "
            "what you remember.",
            "- If something of the goal is missing, unfinished or broken, add it to the list with todo_write: one step for each piece of "
            "work that can be tested by itself, in the order in which it has to be done. Then end your turn without starting on it.",
            "- If nothing is missing, add nothing and end your turn. The project counts as finished then. Do not make up work to fill the time."]
        if asks:
            lines += ["- These steps wait for the user. " + _CLEAR.strip(), *("  " + x for x in _asked(run, asks))]
    else:
        lines += [
            "- Do this step and test it. Then tick it off with todo_write and end your turn. DeskPilot has the changes reviewed, tells you "
            "what was found, and starts the next step by itself. Tick off only what is finished and tested.",
            "- The list is yours, and nobody has to approve it. Add what turns out to be missing, split a step that is too big, and put them in "
            "the order in which they have to be done."]
    lines += [
        "- With todo_write, send only the items that change: what you leave out stays. drop=true removes an open step. Without items it "
        "shows you the whole list.",
        "- Do only what the goal asks for. If you have an idea that goes beyond it, add it with needs_user, so that the user can decide.",
        "- If a step needs the user, such as a decision, a password or a device, do not wait: set needs_user on it, with your question, and "
        "go on with what does not depend on it.",
        "- If you have to wait for a command that takes long, start it with run_background and resume=true, and end your turn."]
    return "\n".join(lines)


def closing_message():
    """What the model gets in front of the news that arrived when the time was over."""
    return "\n".join([
        CLOSING, "The time that the user has set is over, and something has arrived since your last turn. It is below. This turn is there "
        "so that none of it gets lost and the next session can go on from here.", "",
        "- Do not begin a new step and do not repair anything now, whatever the reports below ask for. The next session does that.",
        "- Take in what is below. If a command has ended, read its output.",
        "- Bring your list up to date with todo_write. Tick off only what is finished and tested, and add a step for each finding or "
        "failure that is still open.",
        "- If the project has notes on where the work stands, bring them up to date.",
        "- Then end your turn. DeskPilot writes the report for the user."])


def own(text):
    """Is this a message with which Keep going starts a turn?"""
    return str(text or "").startswith((MARK, CLOSING))


def starts(text):
    """Is this a message of DeskPilot that the model goes on working with? The closing turn finishes nothing that is owed."""
    return not str(text or "").startswith(CLOSING)


def records(run, todos, now):
    """What is certain about the work, for a model whose chat has just been summarized."""
    run = run if run and run["state"] != "ended" else None
    states = state_of(run, todos) if run else [(t["text"], "done" if t["done"] else "open") for t in todos]
    lines = []
    if run:
        left = run["hours"] and ", about %s left" % span(max(0, run["hours"] * 3600 - worked(run, now))) or ""
        lines.append("Keep going is %s%s." % (run["state"], left))
        if run["at"] and run["at"] != LOOK:
            about = [(s, state == "done" and "it is ticked off") for s, state in states if s == run["at"]]
            files = [re.split(r"[\\/]", f)[-1] for f in (run["work"].get(run["at"]) or {}).get("files") or ()]
            facts = [about and about[0][1], *(x for x in _open(run, run["at"]) if x != BROKE), files and "files changed for it: " + names(files)]
            lines.append("The step at hand: %s%s." % (_flat(run["at"]), "".join(" (%s)" % "; ".join(f for f in facts if f) if any(facts) else "")))
    if states:
        parts = ["%d of %d steps are done" % (sum(state == "done" for _, state in states), len(states))]
        for name, wanted in (("Open", "open"), ("Needs the user", "aside")):
            steps = [s for s, state in states if state == wanted]
            parts += ["%s: %s" % (name, names(steps))] if steps else []
        lines.append("The checklist: %s." % ". ".join(parts))
    return lines


def split(text):
    """A message that starts a turn, and what DeskPilot has put behind it, such as a question of an agent."""
    end = text.find("\n\n", text.find("\n\n- ") + 2)
    return (text, "") if end < 0 or "\n\n- " not in text else (text[:end], text[end + 2:])


def task(text):
    """What a message that starts a step asks for, without the words about how to work. "" for any other text."""
    return text[len(MARK):].split("\n- ")[0].strip() if text.startswith(MARK) else ""


def _why(run):
    return run["error"].rstrip(".") if run["why"] == "blocked" and run["error"] else WHY.get(run["why"], run["why"])


def view(run, todos, waits=""):
    """What the page shows of it, or None. `waits`: what holds up the next step."""
    if not run or run["state"] == "ended":
        return None
    steps = state_of(run, todos)
    left = [s for s, state in steps if state == "open"]
    same = run["at"] in left or run["at"] and (run["owed"] or waits in ("turn", "answer", "review", "team", "command"))    # not over yet
    step = run["at"] if same else left[0] if left else ""
    return dict(state=run["state"], why=_why(run), step="" if step == LOOK else step, look=step == LOOK, done=len(_done(run, steps)),
                since=run["since"], spent=run["spent"], hours=run["hours"], asks=[[s, run["asks"][s]] for s, state in steps if state == "aside"],
                waits=waits, retry=run["retry"], error=run["error"])


def _done(run, steps):
    """What this run has finished."""
    return [s for s, state in steps if state == "done" and key(s) not in run["before"]]


def _open(run, step):
    """What is not settled about the work on this step."""
    work = run["work"].get(step) or {}
    return [x for x in (work.get("left"), work.get("waits") and UNREVIEWED, work.get("gap"), run["owed"] and step == run["at"] and BROKE) if x]


def report(run, todos, running=()):
    """What the user reads afterwards. It comes from what DeskPilot has recorded, not from the model. `running`: the commands that
    still work."""
    steps = state_of(run, todos)
    done, listed = _done(run, steps), {s for s, _ in steps}
    rows = [("Done", s) for s in done] + [({"aside": "Needs you", "open": "Not done"}[state], s) for s, state in steps if state != "done"]
    rows += [("Also worked on", s) for s, work in run["work"].items() if s not in listed and (work["files"] or work["left"] or work["gap"])]
    counts = [len(done), sum(state == "aside" for _, state in steps), sum(state == "open" for _, state in steps)]
    unsettled = [s for s in done if _open(run, s)]
    lines = [REPORT, "Keep going %s after %s: %s." % ("is finished" if run["state"] == "ended" else "has stopped", span(run["spent"]), _why(run)),
             "%d step%s done%s, %d need%s you, %d not done." % (counts[0], "s" * (counts[0] != 1), " (%d of them with something open)" % len(unsettled) if unsettled else "", counts[1], "s" * (counts[1] == 1), counts[2]), *spent_on(run),
             *(["Still running: %s. What comes of it reaches the model with your next message." % ", ".join(running)] if running else []), ""]
    for name, step in rows:
        work = run["work"].get(step) or {}
        files, reviews = len(work.get("files") or ()), work.get("reviews") or 0
        facts = [files and "%d file%s changed" % (files, "s" * (files != 1)), reviews and "%d review%s" % (reviews, "s" * (reviews != 1)),
                 *_open(run, step), reviews and not _open(run, step) and "nothing open", name == "Done" and work and not files and "no file changed"]
        if name == "Needs you":
            facts.append("\u201c%s\u201d" % run["asks"][step])
        lines.append("- **%s:** %s%s" % (name + ", with something open" * (name == "Done" and step in unsettled), step, " (%s)" % ", ".join(f for f in facts if f) if any(facts) else ""))
    return "\n".join(lines)
