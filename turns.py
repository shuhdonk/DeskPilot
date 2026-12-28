"""Several chats can work at the same time. What belongs to one running reply is kept in its Turn, one for each chat.

The app has names for these things, such as `_stop_event` or `_run_project`. They mean "of the turn that this code works for":
a thread that was started for a turn knows it (`NOW`), and so does everything it hands to the window. Code that runs for no
turn, such as a click, means the chat on screen. `Turns` answers questions about all chats."""
from contextvars import ContextVar
import threading

NOW = ContextVar("turn", default=None)
FIELDS = dict(
    _run_chat_id=lambda: None, _run_project=str, _run_temperature=lambda: None,
    _connection=lambda: None,                                   # server and model, fixed when it first asks for them
    _busy=bool, _stop_event=threading.Event, _compacting=lambda: None,
    _steer_queue=list,                                          # what the user wrote while it works
    _await_user=int, _read_token=lambda: None,                                            # how many questions wait for the user
    _run_live=lambda: None, _live_call=lambda: None,            # its line in the window, and the tool that runs
    _live_sid_pending=str,                                      # the place in the chat for that tool's output
    _ctx_used_run=int, _delegate_calls_this_turn=int, _expert_calls_this_turn=int,
    _unanswered_prompts=list, _pending_mcp_images=list,
    _memory_url=str, _memory_model=str, _memory_saved=list, _memory_proposed=list,
    _keeps=bool,                                                # Keep going was on, so the checklist gets only what changes
    _cp_done=set, _cp_shell=bool,                               # files it has kept a copy of, and whether it ran a command
    _read_activity=lambda: (None, None, []), _command_activity=lambda: ("", []))


class Turn:
    def __init__(self, chat=None, project=""):
        for name, blank in FIELDS.items():
            setattr(self, name, blank())
        self._run_chat_id, self._run_project = chat, project


class Turns:
    def __init__(self):
        self._by_chat, self.idle = {}, Turn()                   # `idle` is there while the chat on screen does not work

    def begin(self, chat, project=""):
        turn = Turn(chat, project)
        turn._busy = True
        self._by_chat[chat] = turn
        return turn

    def end(self, turn):
        turn._busy = False
        if turn is self.idle:
            turn._stop_event = threading.Event()
        if self._by_chat.get(turn._run_chat_id) is turn:
            del self._by_chat[turn._run_chat_id]

    def of(self, chat):
        """The turn of this chat, or None."""
        return self._by_chat.get(chat) or (self.idle if self.idle._busy and self.idle._run_chat_id in (None, chat) else None)

    def all(self):
        return [t for t in [*list(self._by_chat.values()), self.idle] if t._busy]

    def working(self, chat):
        turn = self.of(chat)
        return turn is not None and turn._busy

    def any(self, project=None):
        """Does any chat work, or any chat of this project?"""
        return any(project is None or t._run_project == project for t in self.all())


def within(turn, fn, *a, **k):
    """Do this for that turn."""
    before = NOW.set(turn)
    try:
        return fn(*a, **k)
    finally:
        NOW.reset(before)


def carry(fn):
    """The same function, for the turn that works now, on whatever thread it will run."""
    turn = NOW.get()
    return fn if turn is None else lambda *a, **k: within(turn, fn, *a, **k)


class _Of:
    def __init__(self, name):
        self.name = name

    def __get__(self, app, kind=None):
        return self if app is None else getattr(app._turn, self.name)

    def __set__(self, app, value):
        setattr(app._turn, self.name, value)

    def __delete__(self, app):
        setattr(app._turn, self.name, FIELDS[self.name]())


class Works:
    """The app's side of it."""

    @property
    def _turns(self):
        return self.__dict__.get("_all_turns") or self.__dict__.setdefault("_all_turns", Turns())

    @property
    def _turn(self):
        return NOW.get() or self._turns._by_chat.get(self.__dict__.get("current_chat_id")) or self._turns.idle


for _name in FIELDS:
    setattr(Works, _name, _Of(_name))
