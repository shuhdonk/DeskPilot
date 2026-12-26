"""One DeskPilot per profile: a second start asks the open one to come to the front, then ends.

The question and its answer are two small files in the profile. A desktop only lets a window forward when the person's
click allows it, so the second start hands that permission on: a token on Linux, a call on Windows."""
import os
import sys
import time
import uuid

ASK, ANSWER = ".show-ask", ".show-answer"


def ask(folder, pid, wait=12.0):               # a first start after an update can take that long
    """"shown", "blocked" when the desktop kept the window back, or "" without an answer."""
    question = folder/(uuid.uuid4().hex+ASK)
    answer = question.with_suffix(ANSWER)
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(pid)
    try:
        part = question.with_suffix(".show-part")
        part.write_text(os.environ.get("XDG_ACTIVATION_TOKEN", ""), "utf-8")
        part.replace(question)
        end = time.monotonic()+wait
        while time.monotonic() < end:
            try:
                return answer.read_text("utf-8")
            except OSError:                                 # not there yet, or still being written
                time.sleep(.05)
    except OSError:
        pass
    finally:
        for f in (question, answer):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
    return ""


def listen(folder, show, stop):
    """Runs in the open DeskPilot until it closes. show(token) brings the window forward and says whether that worked."""
    for f in folder.glob("*.show-*"):                       # from a start that is long over; a recent click gets its answer
        try:
            if time.time()-f.stat().st_mtime > 60:
                f.unlink()
        except OSError:
            pass
    while not stop.wait(.25):
        for question in folder.glob("*"+ASK):
            try:
                token = question.read_text("utf-8")
                try:
                    good = show(token)
                except Exception:
                    good = False
                part = question.with_suffix(".show-part")
                part.write_text("shown" if good else "blocked", "utf-8")
                if question.exists():
                    part.replace(question.with_suffix(ANSWER))
                    question.unlink(missing_ok=True)
                else:
                    part.unlink()
            except OSError:
                pass                                       # it gave up in the meantime, or the file is busy: next round


def words(answer):
    return "" if answer == "shown" else ("DeskPilot is already open.\n\nIf you don't see its window, look in the taskbar. "
                                         "If it was only just started, give it a moment.")


def tell(text):
    print(text, file=sys.stderr)
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showinfo("DeskPilot", text, parent=root)
        root.destroy()
    except Exception:                                      # no display: the terminal has it
        pass


def bring_forward(window, token):
    """window: the pywebview window. A maximized window stays maximized."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        for f in (u.IsIconic, u.SetForegroundWindow, u.ShowWindow):
            f.argtypes = (wintypes.HWND,)+((ctypes.c_int,) if f is u.ShowWindow else ())
        handle = window.native.Handle.ToInt64()
        if u.IsIconic(handle):
            u.ShowWindow(handle, 9)                        # SW_RESTORE: back to what it was before it was minimized
        u.SetForegroundWindow(handle)
        return _soon(lambda: u.GetForegroundWindow() == handle)
    from web_dialogs import on_qt_thread

    def show(_):
        from qtpy.QtCore import Qt
        view = window.native
        if token:
            os.environ["XDG_ACTIVATION_TOKEN"] = token     # Qt uses it for the next activation on Wayland and removes it
        view.setWindowState(view.windowState() & ~Qt.WindowState.WindowMinimized)
        view.show()
        view.raise_()
        view.activateWindow()
    on_qt_thread(show)
    return _soon(lambda: on_qt_thread(lambda _: window.native.isActiveWindow()))


def _soon(true, wait=1.5):
    end = time.monotonic()+wait
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(.1)
    return False
