"""Dictation: what is said becomes text, phrase by phrase, for the chat where it was started.

`Dictation` has one thread that listens and one that writes, so nothing is missed while a phrase is turned into text. It knows no
window, no settings and no sound library: the app gives it the microphone, the speech model and the place for the words."""
import queue
import threading
from collections import deque

LONGEST = 30             # seconds; a longer phrase is cut there
PAUSE = .8               # seconds of quiet that end a phrase
BEFORE = .5              # seconds kept from before the first loud moment, for a soft beginning
ROOM = 5                 # seconds; the quietest moment in them is the noise of the room
ABOVE = 1.5              # speech is this many times as loud as the room
VOICE = 200, 4000        # Hz; only these count, because a fan is loud below them and a hiss above them
SMOOTH = .2              # seconds over which loudness is measured; that of a fan is very different from one moment to the next
MUTED = 3                # seconds without any sound at all, which even a silent room does not have


def phrases(source, over, sound=lambda there: None):
    """The sound of one phrase after the other as raw 16-bit samples, until `over` is set. Then what was said so far is the last one.

    Speech is told from the noise of the room by comparing it with the quietest moment of the last seconds. Words have such moments
    all the time, so it fits a noisy room as well as a quiet microphone, and also when someone speaks at once.
    `sound(False)` is called when the microphone sends nothing at all, as a muted one does, and `sound(True)` when it does again."""
    import numpy
    step = source.CHUNK / source.SAMPLE_RATE
    room, before = deque(maxlen=max(1, round(ROOM / step))), deque(maxlen=max(1, round(BEFORE / step)))

    def power(samples):
        """The mean square of what is in the range of a voice."""
        window = numpy.hanning(len(samples) + 2)[1:-1]
        heard = numpy.abs(numpy.fft.rfft(samples * window)) ** 2
        tones = numpy.fft.rfftfreq(len(samples), 1 / source.SAMPLE_RATE)
        return 2 * float(heard[(tones >= VOICE[0]) & (tones <= VOICE[1])].sum()) / (len(samples) * float((window ** 2).sum()))
    last, phrase, quiet, nothing = deque(maxlen=max(1, round(SMOOTH / step))), [], 0.0, 0.0
    while not over.is_set():
        part = source.stream.read(source.CHUNK)
        if not part:
            break
        samples = numpy.frombuffer(part, dtype=numpy.int16)
        last.append(power(samples))
        level = (sum(last) / len(last)) ** .5
        there = samples.min() != samples.max()
        if there:                                                   # a microphone that has just been opened can begin with nothing at all
            room.append(level)
        if nothing >= MUTED and there:
            sound(True)
        elif nothing < MUTED <= nothing + step and not there:
            sound(False)
        nothing = 0.0 if there else nothing + step
        loud = level > max(20.0, ABOVE * min(room, default=0.0))
        if not phrase and not loud:
            before.append(part)
            continue
        if not phrase:
            phrase, quiet = list(before), 0.0
            before.clear()
        phrase.append(part)
        quiet = 0.0 if loud else quiet + step
        if quiet >= PAUSE or len(phrase) * step >= LONGEST:
            yield b"".join(phrase)
            phrase = []
    if phrase:
        yield b"".join(phrase)


class _Run:
    def __init__(self, chat):
        self.chat, self.state, self.error, self.over, self.sound = chat, "loading", "", threading.Event(), queue.Queue()


class Dictation:
    def __init__(self, load, microphone, hear, deliver, changed=lambda: None):
        """`load()` makes the speech model ready. `microphone()` returns a source as SpeechRecognition has it. `hear(raw, rate)` returns the
        text of a phrase, and `deliver(chat, text)` puts it where the user sees it. Whatever these four raise is shown as the reason.
        `changed()` is called from any thread when `now()` is different."""
        self._load, self._microphone, self._hear, self._deliver, self._changed = load, microphone, hear, deliver, changed
        self._lock, self._run, self._writer = threading.RLock(), None, None

    def on(self):
        """Is it listening, or about to?"""
        run = self._run
        return bool(run and not run.over.is_set())

    def now(self):
        """What the page shows: loading, listening, silent (the microphone sends nothing) or writing the last words, for which chat, and why
        it failed. None: it is off."""
        run = self._run
        return dict(state=run.state, chat=run.chat, error=run.error) if run else None

    def start(self, chat):
        with self._lock:
            if self.on():
                return
            run = self._run = _Run(chat)
        threading.Thread(target=self._listen, args=(run,), name="dictation", daemon=True).start()
        self._changed()

    def stop(self):
        """Close the microphone. What was said until now is still written."""
        with self._lock:
            run = self._run
            if not run or run.over.is_set():
                return
            run.over.set()
            if run.state == "loading":
                self._run = None
            else:
                run.state = "writing"
        self._changed()

    def clear(self):
        """Off, and forget why it failed."""
        self.stop()
        self._run = None
        self._changed()

    def _set(self, run, state):
        with self._lock:
            if run.over.is_set():
                return
            run.state = state
        self._changed()

    def _failed(self, run, error):
        with self._lock:
            run.state, run.error = "", run.error or str(error) or type(error).__name__
            run.over.set()
        self._changed()

    def _listen(self, run):
        writer = None
        try:
            self._load()
            if run.over.is_set():
                return
            source = self._microphone()
            source.__enter__()
            try:
                if getattr(source, "stream", None) is None:
                    raise OSError("the microphone could not be opened. Check that one is connected and chosen in the system's sound settings")
                with self._lock:
                    writer, before = threading.Thread(target=lambda: self._write(run, before), name="dictation-text", daemon=True), self._writer
                    self._writer = writer
                    writer.start()                                  # here, because the next run may wait for it as soon as it is known
                self._set(run, "listening")
                for raw in phrases(source, run.over, lambda there: self._set(run, "listening" if there else "silent")):
                    run.sound.put((raw, source.SAMPLE_RATE))
                if not run.over.is_set():
                    raise OSError("the microphone stopped sending sound")
            finally:
                try:
                    source.__exit__(None, None, None)
                except Exception:                                   # noqa: BLE001  SpeechRecognition fails here when the stream never opened
                    pass
        except Exception as e:                                      # noqa: BLE001  the reason is for the user
            self._failed(run, e)
        finally:
            run.sound.put(None)
            if writer is None:
                self._end(run)

    def _write(self, run, before):
        try:
            if before:
                before.join()                                       # what was said before Stop comes first
            while (sound := run.sound.get()) is not None:
                text = (self._hear(*sound) or "").strip()
                if text:
                    self._deliver(run.chat, text)
        except Exception as e:                                      # noqa: BLE001  the next phrase would fail in the same way
            self._failed(run, e)
        self._end(run)

    def _end(self, run):
        with self._lock:
            if self._run is not run or run.error:
                return
            self._run = None
        self._changed()
