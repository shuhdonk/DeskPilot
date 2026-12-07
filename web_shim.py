# -*- coding: utf-8 -*-
r"""Root shim: what `self.root` means when there is no Tk window.

WHY THIS EXISTS INSTEAD OF REWRITING
`grep -c 'self\.root\.' deskpilot.py` finds ~172 call sites: timers, geometry, title,
icon, WM bindings, DPI calls. Rewriting all of them to touch a pywebview window would be
a large diff through code that works, and every line of it is a chance to break the Tk
build too. The alternative is to keep the name `self.root` and give it the handful of
behaviours those sites actually need.

That is only honest if the shim's surface is *measured*, not guessed - a shim built from
a wish list silently no-ops the calls that mattered. So the method list below came from
enumerating every `self.root.<name>(` in the file (see dev_scripts/_seam.py output);
anything not on that list raises, because a silent no-op in a port is how "the window
never resizes" ships.

THE ONE BEHAVIOUR THAT REALLY MATTERS: after()
Every deferred UI call in the app goes through root.after(). In the Tk build that hands
the callable to the thread that owns the widgets. In the web build the same guarantee is
provided by the pump thread in web_shell, so after() schedules onto that pump. Getting
this wrong is not a crash - it is a race between the pump thread and whatever thread the
callback touches, and it will look like occasional garbled transcript output.
"""
import itertools
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

_ids = itertools.count(1)


class _TkStub:
    """The `root.tk` handle, for the handful of `root.tk.call(...)` probes."""

    def call(self, *args: Any) -> str:
        return ""

    def eval(self, *args: Any) -> str:
        return ""

    def tkvars(self) -> list:
        return []


class WidgetShim:
    """Stand-in for a Tk Label/Button/Checkbutton/Combobox/Frame.

    WHY THIS IS THE RIGHT SHAPE. The class assigns 27 widget attributes to self, and the
    app's worker path touches them almost entirely through `configure(...)`. Measured
    (dev_scripts/_widgets.py): exactly ONE inline widget call survives inside a _post
    lambda in the whole file - speed_label.configure(text=...). So instead of overriding
    the dozen methods that touch widgets, the shell gives every widget name an object
    that accepts the widget API and records what was set.

    Recording rather than discarding matters: _chrome_state() reads these back to build
    the top bar, so the tok/s and context readouts still work. A shim that threw the
    values away would render a UI that looks frozen, and the cause would be invisible.

    Unknown methods raise, because "it silently did nothing" is the failure mode this
    whole port is trying to avoid.
    """

    __slots__ = ("kind", "opts", "_app", "_name")

    def __init__(self, kind: str, app: Any = None, name: str = ""):
        self.kind = kind
        self.opts: Dict[str, Any] = {}
        self._app = app
        self._name = name

    def configure(self, cnf: Optional[dict] = None, **kw: Any) -> Any:
        if cnf is None and not kw:
            return dict(self.opts)
        if isinstance(cnf, str) and not kw:
            return self.opts.get(cnf, "")
        self.opts.update(cnf or {})
        self.opts.update(kw)
        # Any chrome change has to reach the browser, so mark the view dirty here rather
        # than hoping every caller also sets the flag.
        a = self._app
        if a is not None:
            try:
                a._chrome_dirty = True
            except Exception:
                pass
        return None

    config = configure

    def cget(self, key: str) -> Any:
        return self.opts.get(key, "")

    def get(self) -> Any:
        # tk.Variable.get() for the BooleanVars (prompt_var / studio_var).
        return self.opts.get("value", False)

    def set(self, value: Any) -> None:
        self.opts["value"] = value
        a = self._app
        if a is not None:
            try:
                a._chrome_dirty = True
            except Exception:
                pass

    def invoke(self) -> Any:
        fn = self.opts.get("command")
        return fn() if callable(fn) else None

    def select(self) -> None:
        pass

    def deselect(self) -> None:
        pass

    def flash(self) -> None:
        pass

    def bind(self, *a: Any, **k: Any) -> Any:
        return None

    def pack(self, **k: Any) -> None:
        pass

    def grid(self, **k: Any) -> None:
        pass

    def place(self, **k: Any) -> None:
        pass

    def pack_forget(self) -> None:
        pass

    def grid_forget(self) -> None:
        pass

    def destroy(self) -> None:
        pass

    def winfo_exists(self) -> bool:
        return True

    def winfo_ismapped(self) -> bool:
        return True

    def winfo_children(self) -> list:
        return []

    def winfo_width(self) -> int:
        return 800

    def winfo_height(self) -> int:
        return 40

    def update_idletasks(self) -> None:
        pass

    def focus_set(self) -> None:
        pass

    def clipboard_clear(self) -> None:
        pass

    def clipboard_append(self, *a: Any) -> None:
        pass

    def __repr__(self) -> str:
        return "<WidgetShim %s %r text=%r>" % (
            self.kind, self._name, self.opts.get("text", ""))


class ListboxShim:
    """chat_list. Only 7 methods touch it, and only these 10 calls exist in the file:
    bind configure curselection nearest pack delete insert see selection_set size yview.

    It keeps a real item list because _refresh_chat_list() writes it and
    selected_chat_id() reads curselection() - the app's own selection bookkeeping, so
    the shim has to be stateful or delete/rename operate on the wrong chat.
    """

    def __init__(self, app: Any = None):
        self._app = app
        self.items: List[str] = []
        self.sel: List[int] = []
        self.opts: Dict[str, Any] = {}

    def delete(self, first: Any = 0, last: Any = "end") -> None:
        if str(first) == "0" and str(last) in ("end", ""):
            self.items = []
            self.sel = []
            return
        try:
            i = int(first)
            j = len(self.items) if str(last) == "end" else int(last) + 1
            del self.items[i:j]
            self.sel = [s for s in self.sel if not (i <= s < j)]
        except Exception:
            pass

    def insert(self, index: Any, text: str = "", *more: Any) -> None:
        for item in (text,) + more:
            i = len(self.items) if str(index) == "end" else int(index)
            self.items.insert(min(i, len(self.items)), str(item))

    def size(self) -> int:
        return len(self.items)

    def curselection(self) -> Tuple[int, ...]:
        return tuple(self.sel)

    def selection_set(self, first: Any = None, last: Any = None) -> None:
        if first is None:
            return
        i = int(first)
        if i not in self.sel:
            self.sel.append(i)
        if self._app is not None:
            self._app._chrome_dirty = True

    def selection_clear(self, *a: Any) -> None:
        self.sel = []

    def nearest(self, y: Any) -> int:
        # Tk maps a pixel y to the row under it. The web list has no pixel geometry, so
        # the shell passes a row index straight through (web_main sets _y_is_row).
        try:
            i = int(y)
        except Exception:
            return 0
        return max(0, min(i, max(0, len(self.items) - 1)))

    def see(self, index: Any) -> None:
        pass

    def yview(self, *a: Any) -> Tuple[float, float]:
        return (0.0, 1.0)

    def yview_moveto(self, f: float) -> None:
        pass

    def bind(self, *a: Any, **k: Any) -> Any:
        return None

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, str) and not kw:
            return self.opts.get(cnf, "")
        self.opts.update(cnf or {})
        self.opts.update(kw)
        return None

    config = configure
    cget = lambda self, k: self.opts.get(k, "")     # noqa: E731
    def pack(self, **k: Any) -> None: pass
    def grid(self, **k: Any) -> None: pass
    def pack_forget(self) -> None: pass
    def destroy(self) -> None: pass
    def winfo_exists(self) -> bool: return True
    def winfo_ismapped(self) -> bool: return True
    def update_idletasks(self) -> None: pass


class EntryShim:
    """chat_search. get/insert/delete/configure/focus_set/selection_range.

    The search box's value lives in the browser, so get() returns what the shell last
    pushed in (web_main mirrors the JS field into _value on every keystroke). Reading a
    stale value here would silently filter the list to the previous query.
    """

    def __init__(self, app: Any = None):
        self._app = app
        self._value = ""
        self.opts: Dict[str, Any] = {}

    def get(self) -> str:
        return self._value

    def insert(self, index: Any, text: str = "") -> None:
        if str(index) == "0":
            self._value = str(text) + self._value
        else:
            self._value += str(text)

    def delete(self, first: Any = 0, last: Any = None) -> None:
        """Tk semantics: delete(first) removes ONE character; delete(first, last)
        removes first..last INCLUSIVE, and "end" runs to the end of the value.

        ⚠ The first cut had the range form INVERTED: it computed
        `_value[int(first):]`, which KEEPS everything from `first` onward instead of
        removing it. `delete(0, "end")` - the one call the app actually makes, in
        _clear_chat_search() - therefore deleted nothing, and the placeholder insert
        that follows left the box reading '🔎 Search chats…UNIQUE' with the sidebar
        still filtered. Reachable in the web build from Api.open_hit() (clicking a
        search result) and Api.clear_search().
        """
        s = self._value
        try:
            a = int(first)
        except Exception:
            return
        if a < 0:
            a += len(s)
        if last is None:                      # one character
            self._value = s[:a] + s[a + 1:]
            return
        if str(last) == "end":                # ..through the end
            self._value = s[:a]
            return
        try:
            b = int(last)
        except Exception:
            return
        if b < 0:
            b += len(s)
        self._value = s[:a] + s[b + 1:]

    def selection_range(self) -> Tuple[int, int]:
        return (len(self._value), len(self._value))

    def selection_present(self) -> bool:
        return False

    def get_selection(self) -> str:
        return ""

    def icursor(self, i: Any) -> None:
        pass

    def bind(self, *a: Any, **k: Any) -> Any:
        return None

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, str) and not kw:
            return self.opts.get(cnf, "")
        self.opts.update(cnf or {})
        self.opts.update(kw)
        return None

    config = configure
    def cget(self, k: str) -> Any: return self.opts.get(k, "")
    def focus_set(self) -> None: pass
    def pack(self, **k: Any) -> None: pass
    def grid(self, **k: Any) -> None: pass
    def destroy(self) -> None: pass
    def winfo_exists(self) -> bool: return True
    def update_idletasks(self) -> None: pass


class ComboShim:
    """think_combo / temp_combo: get/set/values/bind."""

    def __init__(self, app: Any = None, value: str = ""):
        self._app = app
        self._value = value
        self.opts: Dict[str, Any] = {}

    def get(self) -> str:
        return self._value

    def set(self, value: Any) -> None:
        self._value = "" if value is None else str(value)
        if self._app is not None:
            self._app._chrome_dirty = True

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, str) and not kw:
            return self.opts.get(cnf, "")
        self.opts.update(cnf or {})
        self.opts.update(kw)
        if "values" in kw:
            self.opts["values"] = kw["values"]
        return None

    config = configure
    def cget(self, k: str) -> Any: return self.opts.get(k, "")
    def bind(self, *a: Any, **k: Any) -> Any: return None
    def pack(self, **k: Any) -> None: pass
    def grid(self, **k: Any) -> None: pass
    def destroy(self) -> None: pass
    def winfo_exists(self) -> bool: return True
    def update_idletasks(self) -> None: pass


class VarShim:
    """tk.BooleanVar / StringVar: get/set only."""

    __slots__ = ("_v", "_app")

    def __init__(self, app: Any = None, value: Any = False):
        self._v = value
        self._app = app

    def get(self) -> Any:
        return self._v

    def set(self, v: Any) -> None:
        self._v = v
        if self._app is not None:
            try:
                self._app._chrome_dirty = True
            except Exception:
                pass


class FrameShim:
    """Frame / Panedwindow / _perm_inner: pack, grid, add, forget, slaves."""

    def __init__(self, kind: str = "Frame", app: Any = None):
        self.kind = kind
        self._app = app
        self._kids: list = []
        self.opts: Dict[str, Any] = {}

    def add(self, child: Any = None, **k: Any) -> None:
        if child is not None and child not in self._kids:
            self._kids.append(child)

    def forget(self, child: Any = None) -> None:
        if child in self._kids:
            self._kids.remove(child)

    def slaves(self) -> list:
        return list(self._kids)

    def winfo_children(self) -> list:
        return list(self._kids)

    def pack(self, child: Any = None, **k: Any) -> None:
        if child is not None:
            self.add(child)

    def grid(self, child: Any = None, **k: Any) -> None:
        if child is not None:
            self.add(child)

    def pack_forget(self) -> None: pass
    def grid_forget(self) -> None: pass
    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, str) and not kw:
            return self.opts.get(cnf, "")
        self.opts.update(cnf or {})
        self.opts.update(kw)
        return None

    config = configure
    def cget(self, k: str) -> Any: return self.opts.get(k, "")
    def bind(self, *a: Any, **k: Any) -> Any: return None
    def destroy(self) -> None: self._kids = []
    def winfo_exists(self) -> bool: return True
    def winfo_ismapped(self) -> bool: return True
    def winfo_width(self) -> int:
        """The width the app last ASKED for, not a constant.

        ⚠ This used to `return 800` unconditionally. DeskpilotApp.on_close() and
        _set_sidebar_visible() both persist `settings["sidebar_width"] =
        int(self.sidebar.winfo_width())`, so in the web build every close wrote a fabricated 800
        over the width the user had actually dragged - the drag saved correctly and was then
        clobbered on exit, which is why the pane "never remembers" its size while the window
        does. configure(width=...) is how the app records the width (deskpilot.py:9922 and
        22091), so reading it back is the honest answer. Falls back to the old 800 when nothing
        was ever configured, so behaviour is unchanged for widgets that never had a width.
        """
        try:
            return int(self.opts.get("width", 800))
        except (TypeError, ValueError):
            return 800

    def winfo_height(self) -> int:
        try:
            return int(self.opts.get("height", 40))
        except (TypeError, ValueError):
            return 40

    def update_idletasks(self) -> None: pass
    def sash_position(self, *a: Any) -> tuple: return (0, 0)
    def sash_place(self, *a: Any) -> None: pass


class AfterScheduler:
    """A minimal `after()` implementation: fire fn on a dedicated thread."""

    def __init__(self, fire: Callable[[Callable[[], None]], None]):
        self._fire_raw = fire              # how a callback reaches the UI thread
        self._timers: dict = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="dp-after")
        self._thread.start()

    def after(self, ms: int, fn: Optional[Callable] = None, *args: Any):
        tid = next(_ids)
        when = time.monotonic() + max(0, int(ms)) / 1000.0
        with self._lock:
            self._timers[tid] = [when, fn, args]
        return tid

    def _fire(self, fn: Callable, args: tuple) -> None:
        """Hand the callback to the UI thread.

        Wrapping is unavoidable when there are args, but a bare lambda would show up as
        `<lambda>` in _main_activity, which is the string the hang report prints to say
        WHAT was running when the app froze. Carrying the real qualname over keeps that
        diagnostic honest - it is the whole reason the watchdog exists.
        """
        if not args:
            self._fire_raw(fn)
            return

        def wrapped(_f=fn, _a=args):
            return _f(*_a)

        wrapped.__qualname__ = "%s%s" % (
            getattr(fn, "__qualname__", getattr(fn, "__name__", "after")), "(timer)")
        self._fire_raw(wrapped)

    def after_idle(self, fn: Optional[Callable] = None, *args: Any):
        return self.after(0, fn, *args)

    def after_cancel(self, tid: Any) -> None:
        try:
            with self._lock:
                self._timers.pop(int(tid), None)
        except Exception:
            pass

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            due = []
            with self._lock:
                for tid, (when, fn, args) in list(self._timers.items()):
                    if when <= now:
                        due.append((tid, fn, args))
                        del self._timers[tid]
            for _tid, fn, args in due:
                if fn is None:
                    continue
                try:
                    self._fire(fn, args)
                except Exception:
                    pass          # Tk's after() also swallows callback errors
            time.sleep(0.005)

    def shutdown(self) -> None:
        self._stop.set()


class RootShim:
    """Stands in for the Tk root for the call sites the port does not implement yet.

    Every method here corresponds to a real `self.root.<method>(` in deskpilot.py.
    Unknown attributes raise AttributeError on purpose: a permissive __getattr__ would
    turn "we forgot to port this" into "it silently did nothing".
    """

    def __init__(self, scheduler: AfterScheduler, geometry: str = "1280x800+100+100"):
        self._sched = scheduler
        self._geometry = geometry
        self._title = ""
        self._min = (0, 0)
        self._max: Optional[tuple] = None
        self._state = "normal"
        self._bindings: dict = {}
        self._protocols: dict = {}
        self._alive = True
        self._children: list = []
        # Widgets the app expects to find as root children (it calls winfo_children on
        # the root in a couple of places to find dialogs).
        self._attributes: dict = {}
        self._clip: str = ""

    # ── timers ────────────────────────────────────────────────────────────
    def after(self, ms: int, func=None, *args):
        return self._sched.after(ms, func, *args)

    def after_idle(self, func=None, *args):
        return self._sched.after_idle(func, *args)

    def after_cancel(self, tid):
        self._sched.after_cancel(tid)

    def after_info(self):
        return "nonempty"

    # ── geometry / window management ──────────────────────────────────────
    def geometry(self, spec: Optional[str] = None) -> str:
        if spec:
            self._geometry = spec
        return self._geometry

    def minsize(self, w: Any = None, h: Any = None) -> None:
        if w is not None:
            try:
                self._min = (int(w), int(h or 0))
            except Exception:
                pass

    def maxsize(self, w: Any = None, h: Any = None) -> None:
        self._max = (w, h)

    def title(self, text: Optional[str] = None) -> str:
        if text is not None:
            self._title = text
        return self._title

    def wm_title(self, text=None):
        return self.title(text)

    def state(self, newstate: Optional[str] = None) -> str:
        if newstate:
            self._state = newstate
        return self._state

    def wm_state(self, newstate=None):
        return self.state(newstate)

    def iconbitmap(self, *a: Any, **k: Any) -> None:
        pass

    def iconphoto(self, *a: Any, **k: Any) -> None:
        pass

    def iconname(self, *a: Any, **k: Any) -> None:
        pass

    def attributes(self, key: Any = None, value: Any = None) -> Any:
        if key is None:
            return dict(self._attributes)
        if value is None:
            return self._attributes.get(key, "")
        self._attributes[key] = value
        return None

    def wm_attributes(self, *a: Any, **k: Any) -> Any:
        return None

    def overrideredirect(self, flag: Any = None) -> None:
        pass

    def transient(self, master: Any = None) -> None:
        pass

    def withdraw(self) -> None:
        pass

    def deiconify(self) -> None:
        pass

    def iconify(self) -> None:
        pass

    def lift(self, *a: Any) -> None:
        pass

    def lower(self, *a: Any) -> None:
        pass

    def focus_force(self) -> None:
        pass

    def focus_set(self) -> None:
        pass

    def grab_set(self) -> None:
        pass

    def grab_release(self) -> None:
        pass

    def wait_window(self, *a: Any) -> None:
        pass

    def wait_visibility(self, *a: Any) -> None:
        pass

    def update(self) -> None:
        pass

    def update_idletasks(self) -> None:
        pass

    # ── bindings / protocol ───────────────────────────────────────────────
    def bind(self, sequence: str = "", func=None, add: Any = None) -> Any:
        if func is None:
            return self._bindings.get(sequence)
        self._bindings.setdefault(sequence, []).append(func)
        return None

    def bind_all(self, sequence: str = "", func=None, add: Any = None) -> Any:
        return self.bind(sequence, func, add)

    def unbind(self, sequence: str, funcid: Any = None) -> None:
        self._bindings.pop(sequence, None)

    def protocol(self, name: str = "", func: Any = None) -> Any:
        if func is None:
            return self._protocols.get(name)
        self._protocols[name] = func
        return None

    def wm_protocol(self, name="", func=None):
        return self.protocol(name, func)

    # ── introspection the app uses for guards ─────────────────────────────
    def winfo_exists(self) -> bool:
        return self._alive

    def winfo_ismapped(self) -> bool:
        return self._alive

    def winfo_children(self) -> list:
        return list(self._children)

    def winfo_width(self) -> int:
        return int(self._geometry.split("x")[0].split("+")[0] or 1280)

    def winfo_height(self) -> int:
        try:
            return int(self._geometry.split("x")[1].split("+")[0] or 800)
        except Exception:
            return 800

    def winfo_screenwidth(self) -> int:
        return 1920

    def winfo_screenheight(self) -> int:
        return 1080

    def winfo_rootx(self) -> int:
        return 0

    def winfo_rooty(self) -> int:
        return 0

    def winfo_id(self) -> int:
        return 0

    def winfo_toplevel(self):
        return self

    def winfo_containing(self, *a: Any):
        return None

    def tk_setPalette(self, *a: Any, **k: Any) -> None:
        pass

    def option_add(self, *a: Any, **k: Any) -> None:
        pass

    def call(self, *args: Any) -> Any:
        # A few sites use root.tk.call for the DPI/scaling probes. Returning "" makes
        # them take their documented fallback path instead of raising.
        return ""

    @property
    def tk(self):
        # root.tk.call(...) - the app uses this for `tk scaling`. Returning "" sends
        # every caller down its existing fallback branch.
        return _TkStub()

    def clipboard_clear(self) -> None:
        # NOT a no-op. _tool_set_clipboard calls root.clipboard_clear +
        # root.clipboard_append and then reports success; if the shim discarded those,
        # the model would be told the text was copied when nothing reached the
        # clipboard. That is the worst kind of silent failure, so this talks to the system
        # clipboard, and (v1.2.153) clipboard_append raises TclError like Tk when that fails.
        self._clip = ""
        try:
            from web_dialogs import _win_clipboard_set
            _win_clipboard_set("")
        except Exception:
            pass

    def clipboard_append(self, text: str = "", *a: Any) -> None:
        self._clip = (self._clip or "") + str(text)
        from web_dialogs import _win_clipboard_set
        if not _win_clipboard_set(self._clip):
            from tkinter import TclError
            raise TclError("the system clipboard could not be written")

    def clipboard_get(self) -> str:
        try:
            from web_dialogs import _win_clipboard_get
            return _win_clipboard_get() or ""
        except Exception:
            return self._clip or ""

    def __repr__(self) -> str:
        return "<RootShim %r>" % self._title

    def destroy(self) -> None:
        self._alive = False
        self._sched.shutdown()

    # ── the port's own entry point ────────────────────────────────────────
    def fire_protocol(self, name: str = "WM_DELETE_WINDOW") -> bool:
        fn = self._protocols.get(name)
        if fn is None:
            return False
        try:
            fn()
        except Exception:
            pass
        return True
