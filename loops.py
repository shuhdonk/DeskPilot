"""Notices when a model goes round in circles: within one reply (Circles) and across its tool steps (Steps).

It never judges by length or by the number of steps, only by repetition. Long files, tables and long thinking go on."""
import hashlib
import json
import re

LOOK_EVERY = 1024               # characters between two looks
TAIL = 65536                    # how far back a look goes
_LEAST = {"text": (32768, 4), "thinking": (8192, 4), "tool": (32768, 6)}     # so many characters, and so many times over. A file
_COUNTED = 49152, 8             # can have long equal parts, such as the map of a level. The last one is for circles with a counter
_NUMBER = re.compile(r"\d+")


def _cycle(tail, least, times):
    """The length of a piece that `tail` ends with again and again, or 0."""
    anchor, end = tail[-256:], len(tail)-1
    for _ in range(12):
        at = tail.rfind(anchor, 0, end)
        if at < 0:
            return 0
        size = len(tail)-len(anchor)-at
        need = max(least, size*times)
        if need > len(tail):
            return 0
        if tail[-need:-size] == tail[-need+size:]:
            return size
        end = at+len(anchor)-1
    return 0


class Circles:
    """One reply. `more` takes what has arrived and says whether it goes round in circles. The end may be incomplete."""

    def __init__(self):
        self._tails, self._new = {}, {}

    def more(self, kind, text, key=""):
        """`kind` is "text", "thinking" or "tool", and `key` tells several tool requests apart."""
        if not text:
            return False
        key = kind, key
        self._tails.setdefault(key, []).append(text)
        self._new[key] = self._new.get(key, 0)+len(text)
        if self._new[key] < LOOK_EVERY:
            return False
        self._new[key] = 0
        tail = "".join(self._tails[key])[-TAIL:]
        self._tails[key] = [tail]
        least, times = _LEAST[kind]
        if len(tail) < least:
            return False
        size = _cycle(tail, least, times)
        if not size and kind == "thinking" and len(tail) >= _COUNTED[0]:   # the same with a counter in it. Tables and lists look
            size = _cycle(_NUMBER.sub("0", tail), _COUNTED[0]*3//4, _COUNTED[1])        # like that too, so only thinking is judged by it
        return bool(size)


class Steps:
    """The tool steps of one turn. `done` says how often this call has now brought this result. 1 is the first time.
    `circles` is how often in a row the same thing has happened, also as a group of up to four calls. The same look at
    a file between other steps counts for it too, but later."""
    EDITS = {"write_local_file", "edit_local_file", "apply_patch", "apply_agent_changes"}
    FILES = EDITS | {"read_local_file", "list_directory", "search_files"}   # what these say changes only when files do
    WAITS = {"processes", "check_agents"}       # they ask how something is going
    SLOW_S = 5                                  # so does a command that takes its time
    BACK = 40

    def __init__(self):
        self._past, self._seen, self.circles = [], [], 1

    def stuck(self, limit):
        """How often the same thing has happened, if that is `limit` times or more. A command, a page or a server can have
        a new answer without any change here, so they get twice the time. 0 = not stuck, and never with a limit of 0."""
        return max((n for n, own in self._seen if limit and n >= limit*(1 if own else 2)), default=0)

    def done(self, name, args, result, seconds=0, pictures=()):
        """`pictures` came with the result. Another picture is another result."""
        result, self.circles, self._seen = str(result), 1, []
        if name in self.WAITS or (seconds or 0) >= self.SLOW_S:
            return 1
        call = name+"|"+json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
        mark = call, hashlib.sha1((result+(repr(pictures) if pictures else "")).encode("utf-8", "replace")).hexdigest()
        if name in self.EDITS and result.startswith("OK"):               # a change: what was looked at before may be new now
            self._past = [p for p in self._past if p[0].partition("|")[0] in self.EDITS]
        if any(c == call and m != mark[1] for c, m in self._past):      # the same call brings something new
            self._past = [p for p in self._past if p[0] != call]
        self._past = (self._past+[mark])[-self.BACK:]
        times, own = self._past.count(mark), lambda past: all(p[0].partition("|")[0] in self.FILES for p in past)
        for size in range(1, 5):
            group, n = self._past[-size:], 1
            while len(group) == size and self._past[-size*(n+1):-size*n] == group:
                n += 1
            self._seen.append((n, own(group)))
        if name in self.FILES:
            self._seen.append((times-2, own(self._past[self._past.index(mark):])))
        self.circles = max(n for n, _ in self._seen)
        return times
