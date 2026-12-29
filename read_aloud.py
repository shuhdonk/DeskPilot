"""Read aloud: every reply to its end, one after the other.

`Reader` has one line of replies and one thread that reads them. A new reply waits its turn and never interrupts the one that is
being read. It knows no window, no settings and no sound library: the app gives it the voice and the loudspeaker."""
import queue
import re
import threading
from collections import deque

VOICE_FILES = {          # what both installers bring, with their SHA-256
    "kokoro-v1.0.int8.onnx": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"}
LONGEST = 400            # characters that are spoken in one go; the voice cuts off much longer ones
SPEEDS = 0.75, 1.0, 1.25, 1.5, 1.75, 2.0


def speed_of(value):
    """The speed that this stands for, such as "1.5" from the settings, or None."""
    return next((x for x in SPEEDS if str(value) in (str(x), "%g" % x)), None)


def sentences(text):
    """What is said of a reply: no code, no addresses, no markup. A line of its own, such as a list item, is a sentence of its own."""
    text = str(text or "")
    for _ in range(2):                                              # a picture can be the text of a link
        text = re.sub(r"!?\[([^\[\]\n]*)\]\([^()\n]*(?:\([^()\n]*\)[^()\n]*)?\)", r"\1", text)
    text = re.sub(r"<?https?://[^\s<>)\]]+[^\s<>)\].,;:!?]>?", "a link", text)
    out, fence, quoted = [], "", False
    for line in text.splitlines():
        mark = re.match(r"[\s>]*((?:(?:[-*+]|\d+[.)])\s+)*)(`{3,}(?=[^`]*$)|~{3,})(.*)", line)          # it can begin in a list item
        quote = line.lstrip().startswith(">")
        if fence and (quote or not quoted):                         # the end of a quote also ends the code in it
            if mark and not mark[1] and mark[2].startswith(fence) and not mark[3].strip():
                fence = ""
            continue
        fence, quoted = mark[2] if mark else "", quote
        if fence:
            out.append("Code block.")
            continue
        if re.fullmatch(r"[\s|:=_*-]*", line):                      # empty, a rule, or the line below the head of a table
            continue
        if line.lstrip().startswith("|"):
            line = ", ".join(x.strip() for x in line.strip().strip("|").split("|") if x.strip())
        line = re.sub(r"^\s*(?:>\s*)*(?:[-*+]\s+|#+\s+)?(?:\[[ xX]\]\s+)?", "", line)
        line = re.sub(r"(?<=\d) \* (?=\d)", " times ", line)
        line = " ".join(re.sub(r"[#*_`~|]+|(?<! )>|>(?! )", " ", re.sub(r"\*\*|__|(?<!\w)[*_`]|[*_`](?!\w)", "", line)).split())
        for part in re.split(r"(?<=[.!?])\s+", line):
            while len(part) > LONGEST:
                cut = max(part.rfind(", ", 0, LONGEST) + 1, part.rfind(" ", 0, LONGEST)) if " " in part[:LONGEST] else LONGEST
                out.append(part[:cut].strip())
                part = part[cut:].strip()
            out.append(part)
    return [s for s in out if re.search(r"\w", s)]


class _Reply:
    def __init__(self, parts):
        self.parts, self.over = parts, threading.Event()


class Reader:
    def __init__(self, load, start, wait, hush, changed=lambda: None, speed=1.0):
        """`load()` returns the voice. `start(audio, rate)` begins to play and `wait()` ends with it; `hush()` ends it early.
        `changed()` is called from any thread when `now()` is different."""
        self._load, self._start, self._wait, self._hush, self._changed, self.speed = load, start, wait, hush, changed, speed
        self._lock, self._line, self._reply, self._error = threading.RLock(), deque(), None, ""

    def now(self):
        """What the page shows: how many replies wait behind the one that is read, and why it could not speak. None: it is silent."""
        with self._lock:
            return dict(waiting=len(self._line), error=self._error) if self._reply or self._line or self._error else None

    def add(self, text):
        """Read this reply when all earlier ones are read."""
        parts = sentences(text)
        if not parts:
            return
        with self._lock:
            self._line.append(_Reply(parts))
            if self._reply is None:
                self._reply = self._line.popleft()
                threading.Thread(target=self._run, name="read-aloud", daemon=True).start()
        self._changed()

    def skip(self):
        """Go on with the next reply."""
        with self._lock:
            if self._reply:
                self._reply.over.set()
                self._silence()

    def _silence(self):
        try:
            self._hush()
        except Exception:                                           # noqa: BLE001  whoever wants silence, such as closing the app, goes on
            pass

    def clear(self):
        """Be silent. What waits is dropped, and so is the reason why it could not speak."""
        with self._lock:
            self._line.clear()
            self._error = ""
            self.skip()
        self._changed()

    def _run(self):
        while True:
            why = ""
            try:
                why = self._read(self._reply)
            except Exception as e:                                  # noqa: BLE001  the reason is for the user
                why = str(e) or type(e).__name__
            with self._lock:
                if not self._reply.over.is_set():                   # nobody wants to know why something failed that they have skipped
                    self._error = why
                    if why:
                        self._line.clear()                          # the others would fail in the same way
                self._reply = self._line.popleft() if self._line else None
                last = self._reply is None
            self._changed()
            if last:
                return

    def _read(self, reply):
        """Speak it. The next sentence is made while one is played, so there is no gap. Returns why nothing could be said, or ""."""
        voice, made, failed, said, ended = self._load(), queue.Queue(maxsize=2), [], 0, threading.Event()

        def speak(part):
            speed = self.speed
            return part, speed, voice.create(part, voice="af_heart", speed=speed, lang="en-us")

        def put(what):
            while not (ended.is_set() or reply.over.is_set()):
                try:
                    return made.put(what, timeout=.2)
                except queue.Full:
                    pass

        def make():
            for part in reply.parts:
                if ended.is_set() or reply.over.is_set():
                    return
                try:
                    put(speak(part))
                except Exception as e:                              # noqa: BLE001  one sentence that cannot be spoken
                    failed.append(str(e) or type(e).__name__)
            put(None)
        threading.Thread(target=make, name="read-aloud-voice", daemon=True).start()
        try:
            while not reply.over.is_set():
                try:
                    ready = made.get(timeout=.2)
                except queue.Empty:
                    continue
                if ready is None:
                    return "" if said else failed[0] if failed else ""
                part, speed, sound = ready
                if speed != self.speed:                             # it was changed since this sentence was made
                    sound = speak(part)[2]
                if reply.over.is_set():
                    break
                self._start(*sound)                                 # without the lock: a loudspeaker can take seconds to open
                with self._lock:
                    if reply.over.is_set():                         # skip() came while it opened, so it had nothing to silence
                        self._silence()
                        break
                    self._error = ""
                self._wait()
                said += 1
        except Exception:
            if not reply.over.is_set():
                raise
        finally:
            ended.set()
        return ""
