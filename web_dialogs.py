# -*- coding: utf-8 -*-
r"""Dialog and clipboard routing for the web shell.

WHY MONKEYPATCH INSTEAD OF OVERRIDING METHODS
deskpilot.py has 29 `messagebox.*`, 2 `simpledialog.*` and 2 real `filedialog.*` call
sites (measured: dev_scripts/_dialogs.py). Overriding the ~17 methods that contain them
would be a bigger diff than the thing it replaces, and any new dialog added to the app
later would silently pop a hidden Tk window in the web build. Replacing the two module
objects the app imported covers every site, present and future, in one place.

THE ONE HARD PART: a blocking ask() on the UI thread.
`messagebox.askyesno` must RETURN a value, and in the web build it is often called ON
the pump thread (e.g. _ask_permission_modal posts its dialog to the UI thread). So the
sequence is: push a modal into the page, then block THIS thread on an Event. That is
safe because the answer arrives on a different thread - pywebview invokes JS bridge
calls on its own worker, never on the pump - so the pump can wait without deadlocking.
The transcript freezes while a modal is open, which is what a modal is for.

CLIPBOARD
The Tk build uses root.clipboard_clear/append. A no-op shim would make the
`set_clipboard` tool report success while doing nothing - the worst kind of bug, because
the model believes it. So this uses the Win32 clipboard directly, which works from any
thread and needs no Tk interpreter.
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional


def desktop_file_window(env, platform, qt=None) -> None:
    """Before the window opens. Linux: choose files in the desktop's own window, with its places and network shares, and not
    in Qt's plain one. The desktop offers it as a "portal". Without one Qt would act as if the user had pressed Cancel, so
    it is only used when all of it is installed. A theme that the user has set stays."""
    from pathlib import Path
    if platform != "linux" or env.get("QT_QPA_PLATFORMTHEME"):
        return
    try:
        if qt is None:
            from importlib.util import find_spec
            qt = Path(next(iter(find_spec("PyQt6").submodule_search_locations)))
        places = [Path(d) for d in [env.get("XDG_DATA_HOME") or Path.home() / ".local/share",
                                    *(env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(os.pathsep)] if str(d)]
        if (any(qt.glob("Qt*/plugins/platformthemes/libqxdgdesktopportal.so"))
                and any((d / "dbus-1/services/org.freedesktop.portal.Desktop.service").is_file() for d in places)
                and any("portal.FileChooser" in f.read_text("utf-8", "replace") for d in places
                        for f in (d / "xdg-desktop-portal/portals").glob("*.portal"))):
            env["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"
    except Exception:
        pass                                    # the plain window works too


class EditClipboard:
    """Clipboard operations shared by DeskPilot's secondary editor windows."""

    def copy_text(self, text: str) -> dict:
        return {"ok": bool(_win_clipboard_set(str(text)))}

    def paste_text(self) -> dict:
        return {"text": _win_clipboard_get() or ""}


SHARED_UI = ("edit_menu.js", "select_menu.js")


def with_font(page, size):
    """A page of its own with the UI font size from Settings. It has --fs:12px in its :root."""
    return page.replace("--fs:12px", "--fs:%dpx" % size, 1)


def with_edit_menu(html: str) -> str:
    """Load what every window has: the right-click menu, without composer-specific features, and the lists of choices."""
    script = "\n".join((Path(__file__).resolve().parent / "ui" / name).read_text("utf8") for name in SHARED_UI)
    prefix = """<script>(() => {
      const api = () => window.pywebview?.api;
      const toast = message => {
        const note = document.createElement("div");
        note.style.cssText = "position:fixed;bottom:12px;left:12px;background:#252936;color:white;padding:10px;z-index:2147483647";
        note.textContent = message;
        (document.querySelector("dialog[open]") || document.body).appendChild(note);
        setTimeout(() => note.remove(), 2500);
      };
    """
    return html.replace("</body>", prefix + script + "\n})();</script></body>", 1)

# v1.2.151: this module used to bind the Win32 clipboard at IMPORT time, which made
# `import web_dialogs` raise AttributeError on Linux (ctypes has no windll there) - and
# web_main.py imports this module unconditionally, so DeskPilot could not start on Linux
# at all. Everything else in this file (the dialog routers, js_quote) is plain Python and
# portable. So the Win32 binding is now Windows-only. v1.2.153: elsewhere the two clipboard
# helpers use _linux_clipboard_*; as no-ops they broke every Copy and Paste button there.
_IS_WINDOWS = os.name == "nt"

user32 = ctypes.windll.user32 if _IS_WINDOWS else None
kernel32 = ctypes.windll.kernel32 if _IS_WINDOWS else None

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# ctypes defaults every return type to c_int, which is 32 bits; a HANDLE is 64 on this
# build (measured: sizeof(c_void_p) == 8). Without these, GlobalAlloc's handle was
# truncated and GlobalLock failed with error 6 (ERROR_INVALID_HANDLE) - the clipboard
# write silently did nothing. Verified both ways in dev_scripts/_clip.py.
if _IS_WINDOWS:
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]


# ── Linux clipboard (v1.2.153) ───────────────────────────────────────────────
# pywebview's Linux window is Qt, and Qt's clipboard may only be touched on the thread that runs the
# window. Callers are the pump and bridge threads, so the job hops over with a queued signal.
_qt_hop: Any = None
_qt_lock = threading.Lock()


def _qt_clipboard(job: Callable[[Any], Any]) -> Any:
    return on_qt_thread(lambda qapp: job(qapp.clipboard()))


def on_qt_thread(job: Callable[[Any], Any], wait: float = 3.0) -> Any:
    """job(application) run on Qt's thread. None without Qt, on an error or after `wait` seconds."""
    global _qt_hop
    try:
        from qtpy.QtCore import QObject, Qt, QThread, Signal, Slot
        from qtpy.QtWidgets import QApplication
        qapp = QApplication.instance()
        if qapp is None:
            return None
        if QThread.currentThread() == qapp.thread():
            return job(qapp)
        with _qt_lock:
            if _qt_hop is None:
                class Hop(QObject):
                    go = Signal(object)

                    @Slot(object)
                    def run(self, fn):
                        fn()
                hop = Hop()
                hop.moveToThread(qapp.thread())
                hop.go.connect(hop.run, Qt.ConnectionType.QueuedConnection)
                _qt_hop = hop                    # kept for good: never destroyed on a wrong thread
        box: Dict[str, Any] = {}
        done = threading.Event()

        def fn():
            try:
                box["r"] = job(QApplication.instance())
            except Exception as e:
                _warn("window: %s" % e)
            finally:
                done.set()
        _qt_hop.go.emit(fn)
        done.wait(wait)
        return box.get("r")
    except Exception as e:
        _warn("window: %s: %s" % (type(e).__name__, e))
        return None


def _wl_tool(name: str) -> Optional[str]:
    """wl-copy / wl-paste when installed. Wayland lets a normal window use the clipboard only while it
    has the focus, so the AI's clipboard tools need these when another window is in front."""
    return shutil.which(name) if os.environ.get("WAYLAND_DISPLAY") else None


def _linux_clipboard_set(text: str) -> bool:
    if not text:
        # v1.2.154: never emptied. A clipboard manager (KDE's Klipper) may answer an empty clipboard by
        # putting the old text back, and every clear here is followed at once by the new text, which
        # that could overwrite. Writing the new text replaces the old anyway.
        return False
    exe = _wl_tool("wl-copy")
    if exe:
        try:
            # DEVNULL, not pipes: wl-copy stays in the background to serve the text
            if subprocess.run([exe], input=text.encode("utf-8"),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=3).returncode == 0:
                return True
        except Exception as e:
            _warn("wl-copy: %s" % e)

    def put(cb):
        cb.setText(text)
        return True
    return bool(_qt_clipboard(put))


def _linux_clipboard_get() -> Optional[str]:
    exe = _wl_tool("wl-paste")
    if exe:
        try:
            r = subprocess.run([exe, "--no-newline", "--type", "text"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=3)
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace")
        except Exception as e:
            _warn("wl-paste: %s" % e)
    return _qt_clipboard(lambda cb: cb.text())


def _open_clipboard() -> bool:
    """One program at a time may have the Windows clipboard open, and clipboard history opens it
    right after every change. So ask for up to 0.3 s (v1.2.153) instead of giving up at once."""
    for _ in range(15):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def _win_clipboard_set(text: str) -> bool:
    """Put UTF-16 text on the clipboard. Returns False rather than raising."""
    if not _IS_WINDOWS:
        return _linux_clipboard_set(text)
    try:
        data = (text + "\0").encode("utf-16-le")
        if not _open_clipboard():
            return False
        try:
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not h:
                return False
            p = kernel32.GlobalLock(h)
            if not p:
                # GlobalLock can fail (out of memory, or the block moved in a way the
                # allocator refuses). ctypes.memmove(0, data, n) is not a Python exception -
                # it is a write to address zero, which takes the whole process down. The
                # except below cannot save us from that, so the NULL has to be tested.
                kernel32.GlobalFree(h)
                return False
            try:
                ctypes.memmove(p, data, len(data))
            finally:
                kernel32.GlobalUnlock(h)
            ok = bool(user32.SetClipboardData(CF_UNICODETEXT, h))
            if not ok:
                # On success the SYSTEM owns h and freeing it would corrupt the clipboard.
                # On failure nobody ever will, so release it here rather than leak per copy.
                kernel32.GlobalFree(h)
            return ok
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _win_clipboard_get() -> Optional[str]:
    if not _IS_WINDOWS:
        return _linux_clipboard_get()
    try:
        if not _open_clipboard():
            return None
        try:
            if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return None
            h = user32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return None
            p = kernel32.GlobalLock(h)
            if not p:
                return None
            try:
                s = ctypes.wstring_at(p)
            finally:
                kernel32.GlobalUnlock(h)
            return s
        finally:
            user32.CloseClipboard()
    except Exception:
        return None


def _warn(msg: str) -> None:
    """One line to stderr. Dialog failures used to be swallowed whole; a silent `return ()`
    is indistinguishable from the user pressing Cancel, which is how 'the button does
    nothing' survived this long without a single diagnostic."""
    try:
        import sys
        print("[Deskpilot web] %s" % msg, file=sys.stderr)
    except Exception:
        pass


try:                                     # pywebview owns these values; borrow them if present
    from webview import FileDialog as _FD
    _FD_OPEN, _FD_FOLDER, _FD_SAVE = _FD.OPEN, _FD.FOLDER, _FD.SAVE
except Exception:                        # headless/unit-test import without pywebview
    _FD_OPEN, _FD_FOLDER, _FD_SAVE = 10, 20, 30


class FileDialogRouter:
    """tkinter.filedialog, routed to the OS picker through the pywebview window.

    Five call sites use it (attach files, export chat, three folder pickers). Patching
    the module object the app imported covers all of them at once; overriding each method
    would miss the next one added.

    create_file_dialog is called on the window, which marshals to the GUI thread
    internally. It is invoked from the pump thread here, so it must not be made to wait
    on anything the pump also services - it is not.
    """

    # NOT tkinter's numbers. These are handed to pywebview's Window.create_file_dialog,
    # whose winforms backend dispatches on FileDialog.OPEN/FOLDER/SAVE (10/20/30); with the
    # Tk values no branch matched and the dialog silently returned None. Imported rather than
    # hard-coded so a pywebview version bump cannot quietly break every picker again.
    OPEN = _FD_OPEN
    SAVE = _FD_SAVE
    FOLDER = _FD_FOLDER

    def __init__(self, win_getter):
        self._win = win_getter

    @staticmethod
    def _types(filetypes):
        """Tk's [("Supported files", "*.png *.jpg"), ...] -> pywebview's filter strings.

        pywebview wants one string per filter, 'Description (*.ext;*.ext)', and runs each
        entry through parse_file_type(), which raises TypeError on anything that is not a str
        (the old code passed (label, [globs]) tuples - so the dialog died before reaching the
        backend). Tk separates globs with spaces; they become semicolons here. Returns () and
        never None: create_file_dialog iterates the value unconditionally before it ever
        reaches the backend, so None raises too."""
        out = []
        for label, globs in (filetypes or []):
            g = [x.strip() for x in str(globs).split() if x.strip()]
            if not g:
                continue
            name = re.sub(r"[^\w ]", "", str(label)).strip() or "Files"   # regex allows \w and space only
            out.append("%s (%s)" % (name, ";".join(g)))
        return tuple(out)

    def askopenfilenames(self, parent=None, title="", filetypes=None,
                         initialdir=None, **k):
        w = self._win()
        if w is None:
            return ()
        try:
            res = w.create_file_dialog(self.OPEN, file_types=self._types(filetypes),
                                       directory=initialdir or "",
                                       allow_multiple=True)
        except Exception as e:
            # Cancel returns () cleanly; this path is a real defect. Returning quietly made
            # the 📎 button indistinguishable from 'user pressed Escape'. Not a traceback on
            # purpose - the launch probe greps for that word, and a dialog error should be
            # visible in the console without failing the gate.
            _warn("open dialog failed: %s: %s" % (type(e).__name__, e))
            return ()
        return tuple(res or ())

    def askopenfilename(self, parent=None, title="", filetypes=None,
                        initialdir=None, **k):
        r = self.askopenfilenames(title=title, filetypes=filetypes,
                                  initialdir=initialdir)
        return r[0] if r else ""

    def asksaveasfilename(self, parent=None, title="", filetypes=None,
                          initialdir=None, defaultextension="", **k):
        w = self._win()
        if w is None:
            return ""
        try:
            res = w.create_file_dialog(self.SAVE, file_types=self._types(filetypes),
                                       save_filename=k.get("initialfile", ""), directory=initialdir or "")
        except Exception as e:
            _warn("save dialog failed: %s: %s" % (type(e).__name__, e))
            return ""
        if not res:
            return ""
        p = res[0] if isinstance(res, (list, tuple)) else res
        if defaultextension and not str(p).lower().endswith(str(defaultextension).lower()):
            p = str(p) + str(defaultextension)
        return str(p)

    def askdirectory(self, parent=None, title="", initialdir=None, **k):
        w = self._win()
        if w is None:
            return ""
        try:
            res = w.create_file_dialog(self.FOLDER, directory=initialdir or "")
        except Exception as e:
            _warn("folder dialog failed: %s: %s" % (type(e).__name__, e))
            return ""
        if not res:
            return ""
        return str(res[0] if isinstance(res, (list, tuple)) else res)


class DialogRouter:
    """Replaces tkinter's messagebox / simpledialog for the web build.

    `ask` shows a modal in the page and BLOCKS the calling thread until the bridge
    answers or the timeout expires. `show*` is fire-and-forget.
    """

    def __init__(self, push: Callable[[str, dict], None]):
        self._push = push
        self._pending: Dict[str, threading.Event] = {}
        self._answers: Dict[str, Any] = {}
        self._lock = threading.Lock()
        self._ids = 0

    # ── the bridge side ───────────────────────────────────────────────────
    def answer(self, key: str, value: Any) -> None:
        with self._lock:
            ev = self._pending.get(str(key))
            if ev is not None:                   # else nobody waits for it any more
                self._answers[str(key)] = value
                ev.set()

    # ── blocking ──────────────────────────────────────────────────────────
    def _ask(self, kind: str, title: str, message: str,
             default: Any = None, timeout: Optional[float] = 300.0,
             cancel: Optional[Callable[[], bool]] = None,
             extra: Optional[dict] = None, prefill: Any = None) -> Any:
        with self._lock:
            self._ids += 1
            key = str(self._ids)
            ev = threading.Event()
            self._pending[key] = ev
        # `message` may be multi-line (a tool preview). It is delivered verbatim and
        # rendered with preserved newlines by #m-msg, so what the user approves is
        # exactly the string the app produced (test_permission.py R7).
        payload = {"kind": kind, "title": title, "message": message, "key": key}
        if prefill is not None and str(prefill) != "":
            # Separate from `default` on purpose. `default` is the SAFE ANSWER returned when
            # nobody answers (timeout, or Stop), and for a permission prompt that must stay
            # False. `prefill` only seeds the text box. Conflating them would make an
            # unanswered rename return the old name as if the user had confirmed it.
            payload["prefill"] = str(prefill)
        if extra:
            payload.update(extra)      # e.g. the option buttons for a question
        self._push("dialog", payload)
        # Wait in slices so a Stop press can release the worker BEFORE the timeout. The
        # Tk modal did this for the same reason: a worker abandoned by Stop must not sit
        # holding a modal nobody is waiting for.
        #
        # timeout=None means WAIT INDEFINITELY (owner 2026-11-13: "when I am away from the
        # computer and you ask me something, can it not end until i respond"). The 300 s default
        # silently answered "not answered" five minutes after the owner stepped away. There is no
        # deadline in this branch, so the ONLY exits are an answer or cancel() - which the caller
        # wires to (closed or stop_event). Stop, window close and app shutdown therefore still
        # release the worker promptly, so an unbounded wait cannot become an unkillable hang.
        got = False
        deadline = None if timeout is None else time.monotonic() + timeout
        while deadline is None or time.monotonic() < deadline:
            if ev.wait(timeout=0.2):
                got = True
                break
            if cancel is not None and cancel():
                break
        with self._lock:
            self._pending.pop(key, None)
            val = self._answers.pop(key, None)
        if not got:
            self._push("dismiss", {"key": key})
            # Nobody answered (timeout, cancel, or the indefinite wait was cut short by Stop).
            # `default` is the caller's safe answer, and for a permission prompt the caller passes
            # False - never grant on a timeout.
            return default
        return val if val is not None else default

    def askyesno(self, title: str = "", message: str = "", **k: Any) -> bool:
        cancel = k.pop("_cancel", None)
        return bool(self._ask("yesno", title, message, default=False, cancel=cancel))

    def askpermission(self, title: str = "", message: str = "", **k: Any) -> Optional[str]:
        """Allow / Always allow / Deny. Returns "always", "allow", or None (refused).

        Deliberately a SEPARATE kind from askyesno rather than a third button bolted onto it:
        askyesno's bool contract is pinned by test_permission.py and used by ordinary confirm
        dialogs, which must not grow an "always" option. None is the refusal so the caller cannot
        mistake a timeout for a grant - the same safe default askyesno uses.
        """
        cancel = k.pop("_cancel", None)
        v = self._ask("permission", title, message, default=None, cancel=cancel)
        s = str(v).strip().lower() if v is not None else ""
        return s or None

    def askquestion(self, question: str, options=None, timeout: Optional[float] = None, **k: Any) -> Optional[str]:
        """A question with optional option buttons. Returns the answer text, or None.

        Reuses the same sliced wait as every other dialog, so Stop releases the worker before the
        timeout instead of leaving a question on screen nobody is waiting for.
        """
        cancel = k.pop("_cancel", None)
        opts = [str(o) for o in (options or []) if str(o).strip()]
        # A title is passed rather than "": the page falls back to "Confirm" for an empty one,
        # which is the wrong framing for a question and would read like a yes/no prompt.
        # timeout=None, unless the user is known to be away (Keep going): a question waits until it is answered, dismissed, Stop pressed or the
        # window closed. Permission prompts deliberately KEEP the 300 s default - they fail closed
        # (default=False / None), and a gate that grants nothing on timeout is the safe direction
        # to leave a security prompt, so changing it is the owner's call, not an incidental one.
        v = self._ask("question", "DeskPilot is asking", question, default=None, cancel=cancel,
                      timeout=timeout,
                      extra={"options": opts})
        s = str(v).strip() if v is not None else ""
        return s or None
    def askokcancel(self, title: str = "", message: str = "", **k: Any) -> bool:
        return bool(self._ask("okcancel", title, message, default=False))

    def askyesnocancel(self, title: str = "", message: str = "",
                       **k: Any) -> Optional[bool]:
        v = self._ask("yesnocancel", title, message, default=None)
        return v if v is None else bool(v)

    def askstring(self, title: str = "", message: str = "",
                  initialvalue: Any = None, **k: Any) -> Optional[str]:
        # initialvalue was accepted and dropped: the box opened empty, so renaming a chat
        # meant retyping its whole title, and a caller reading "empty = unchanged" got a
        # reset instead of a no-op. Sent as `prefill`, NOT as `default` - default is the
        # answer returned when nobody answers at all.
        return self._ask("string", title, message, prefill=initialvalue, cancel=k.pop("_cancel", None))

    def askinteger(self, title: str = "", message: str = "",
                   initialvalue: Any = None, **k: Any):
        return self._ask("integer", title, message, prefill=initialvalue)

    # ── non-blocking ──────────────────────────────────────────────────────
    def _show(self, level: str, title: str, message: str) -> str:
        self._push("toast", {"level": level, "title": title, "message": message})
        return "ok"

    def showinfo(self, title: str = "", message: str = "", **k: Any) -> str:
        return self._show("info", title, message)

    def showwarning(self, title: str = "", message: str = "", **k: Any) -> str:
        return self._show("warn", title, message)

    def showerror(self, title: str = "", message: str = "", **k: Any) -> str:
        return self._show("error", title, message)


class SimpleDialogRouter:
    """tkinter.simpledialog has 2 call sites; both are askstring-shaped."""

    def __init__(self, dialogs: DialogRouter):
        self._d = dialogs

    def askstring(self, title: str = "", prompt: str = "", **k: Any):
        return self._d.askstring(title, prompt, **k)

    def askinteger(self, title: str = "", prompt: str = "", **k: Any):
        return self._d.askinteger(title, prompt, **k)


def js_quote(s: str) -> str:
    return json.dumps(s if s is not None else "", ensure_ascii=False)
