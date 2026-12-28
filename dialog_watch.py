"""Windows and Linux command dialog monitor. Keep raw window text out of logs and model requests."""
import sys
import ctypes as c

LINUX = sys.platform.startswith("linux")


def supported():
    return os.name == "nt" or LINUX


def diagnostic():
    if LINUX:
        import linux_dialog
        return linux_dialog.diagnostic()
    return {"ok": os.name == "nt", "message": "Windows native dialog monitor."}

import os
import re
import threading
import time
import turns
from collections import deque
from dataclasses import dataclass

DEFAULT = dict(mode="Monitor", delay=8, limit=2, quiet=120, notify=True, preview=False)
MODES = ("Off", "Monitor", "Automatic", "AI Adaptive")
LOCK = threading.RLock()
ACTIVE = set()
HISTORY = deque(maxlen=150)


def options(settings):
    obj = settings.get("dialog_watch", {}) if isinstance(settings,dict) else {}
    if not isinstance(obj, dict):
        obj = {}
    cfg = DEFAULT.copy()
    if obj.get("mode") in MODES:
        cfg["mode"] = obj["mode"]
    for key, low, high in (("delay", 3, 120), ("limit", 1, 5), ("quiet", 15, 3600)):
        if type(obj.get(key)) is int:
            cfg[key] = min(high, max(low, obj[key]))
    for key in ("notify", "preview"):
        if type(obj.get(key)) is bool:
            cfg[key] = obj[key]
    return cfg


@dataclass(frozen=True)
class Dialog:
    hwnd: int
    pid: int
    title: str
    text: str
    ok: int
    standard: bool


def classify(d):
    if not d.standard or not d.ok or not d.text.strip():
        return ""
    text = (d.title + " " + d.text).lower()
    if re.search(r"\?|(?:^|\W)(?:yes|confirm|sav\w*|unsaved|discard\w*|overwrit\w*|replac\w*|destroy\w*|delet\w*|remov\w*|eras\w*|format\w*|reset|writ\w*|modify|chang\w*|encrypt\w*|decrypt\w*|permanent\w*|consent|transfer|upload|approve|authorize|danger|permission|access|security|trust|allow|admin\w*|elevat\w*|sign|password|credentials?|login|key|token|install\w*|uninstall\w*|download|run|execute|send|submit|payment|purchase|license|agree|accept|grant|close|quit|terminate|restart|reboot|shutdown|continue|proceed|retry|ignore|warning|lost|loss|will|click|press|would|want|please)\b", text):
        return ""
    for label, pattern in (
        ("Missing resource", r"\b(?:file not found|path not found|cannot find the (?:file|path) specified|module not found)\b"),
        ("Read error", r"\b(?:failed to (?:read|load|open)|could not (?:read|load|open)|unable to (?:read|load|open)|read error)\b"),
        ("Application error", r"\b(?:unhandled exception|runtime error|application error|unexpected error|assertion failed)\b"),
        ("Connection error", r"\b(?:connection refused|connection timed out|network error|connection failed)\b")):
        if re.search(pattern, d.text, re.I):
            return label
    return ""


if os.name == "nt":
    from ctypes import wintypes as w
    user = c.WinDLL("user32")
    kernel = c.WinDLL("kernel32")
    ptr = c.c_void_p
    cb = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    kernel.OpenProcess.restype = ptr
    user.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ptr]
    user.SendMessageTimeoutW.restype = c.c_ssize_t


def owned(hwnd, handle):
    pid = w.DWORD()
    user.GetWindowThreadProcessId(ptr(hwnd), c.byref(pid))
    if not pid.value or not handle:
        return 0
    process = kernel.OpenProcess(0x1000, False, pid.value)
    if not process:
        return 0
    try:
        yes = w.BOOL()
        if kernel.IsProcessInJob(ptr(process), ptr(handle), c.byref(yes)) and yes.value:
            return pid.value
        return 0
    finally:
        kernel.CloseHandle(ptr(process))


def send(hwnd, message, a=0, b=0, timeout=120):
    result = c.c_size_t()
    if not user.SendMessageTimeoutW(hwnd, message, a, b, 0x23, timeout, c.byref(result)):
        raise TimeoutError()
    return result.value


def classname(hwnd):
    buf = c.create_unicode_buffer(128)
    user.GetClassNameW(ptr(hwnd), buf, len(buf))
    return buf.value


def caption(hwnd):
    buf = c.create_unicode_buffer(2048)
    if send(hwnd, 13, len(buf), c.addressof(buf)) >= len(buf)-1:
        raise ValueError("Truncated dialog")
    return buf.value


def inspect_window(hwnd, handle):
    if not user.IsWindowVisible(ptr(hwnd)) or classname(hwnd) != "#32770":
        return
    pid = owned(hwnd, handle)
    if not pid or not user.IsWindowEnabled(ptr(hwnd)):
        return
    children = []
    @cb
    def collect(child, _):
        children.append(child)
        return len(children) <= 24
    user.EnumChildWindows(ptr(hwnd), collect, 0)
    standard = 0 < len(children) <= 24
    lines, buttons = [], []
    try:
        title = caption(hwnd)
        for child in children[:24]:
            kind = classname(child)
            if owned(child, handle) != pid:
                standard = False
                break
            style = user.GetWindowLongW(ptr(child), -16)
            if kind == "Button":
                # A native MB_OK often gives its only OK button IDCANCEL (2).
                buttons.append(child)
                if (style & 15) not in (0, 1) or user.GetDlgCtrlID(ptr(child)) not in (1, 2) or \
                   caption(child).strip().lower() != "ok" or not user.IsWindowEnabled(ptr(child)) or \
                   not user.IsWindowVisible(ptr(child)):
                    standard = False
            elif kind == "Static" and (style & 31) in (0, 1, 2, 12):
                lines.append(caption(child))
            elif kind != "Static" or (style & 31) != 3:
                standard = False
    except (TimeoutError, ValueError):
        return Dialog(hwnd, pid, "", "", 0, False)
    ok = buttons[0] if len(buttons) == 1 else 0
    return Dialog(hwnd, pid, title, "\n".join(lines), ok, standard and bool(lines))


def scan(handle):
    windows = []
    @cb
    def collect(hwnd, _):
        windows.append(hwnd)
        return True
    user.EnumWindows(collect, 0)
    return [d for h in windows if (d := inspect_window(h, handle))]


def adaptive(client, model, category, attempts):
    # Only a veto is possible. The model never supplies a button or gets screen contents.
    response = client.with_options(timeout=12, max_retries=0).chat.completions.create(
        model=model, messages=[dict(role="user", content=(
            "A command is blocked on an error notice with only an OK button. The error category will be reported to the agent. Answer ACK to acknowledge the error "
            "and let the command return, or WAIT if human review is preferable. No retry or other "
            "action is possible. Reply with only ACK or WAIT. Error category: "+category+
            ". Prior acknowledgements on this command: "+str(attempts)))], max_tokens=1536)
    choice = response.choices[0]
    return getattr(choice,"finish_reason","stop") == "stop" and (choice.message.content or "").strip() == "ACK"


class Watch:
    def __init__(self, app, proc, handle, chat, label, cpu, cancel=None):
        self.app, self.proc, self.handle = app, proc, int(handle or 0)
        self.chat, self.label, self.cpu, self.cancel = chat, label, cpu, cancel
        self.cfg = options(app.settings)
        self.stop = threading.Event()
        self.gate = threading.RLock()
        self.events = deque(maxlen=12)
        self.last = time.monotonic()
        self.previous_cpu = None
        self.warned = False
        self.pending = {}
        self.unresolved = {}
        self.seen = set()
        self.attempts = 0
        self.check = None
        self.model = app.settings.get("model_name","")
        self.endpoint = app.settings.get("server_url","")
        self.current = []
        self.linux = False
        self.checked_at = 0

    def signal(self):
        self.last = time.monotonic()

    def event(self, message, notify=True):
        self.events.append(message)
        with LOCK:
            HISTORY.append((self.app, self.chat, dict(at=time.strftime("%H:%M:%S"), label=self.label, message=message)))
        try:
            self.app._chrome_dirty = True
            if notify and self.cfg["notify"] and hasattr(self.app, "_queue_toasts"):
                self.app._queue_toasts([dict(level="info", message=self.label+" · "+message)])
        except Exception:
            pass

    def report(self):
        if not self.events:
            return ""
        return "\n[DeskPilot dialog monitor]\n"+"\n".join(self.events)+"\nCheck the actual result before claiming success."

    def close(self):
        self.stop.set()
        with self.gate:
            if self.handle and self.attempts and self.proc.poll() is not None:
                self.event("Command exited with code "+str(self.proc.returncode)+" after acknowledgement.", False)
            self.handle = 0
            self.current = []
        with LOCK:
            ACTIVE.discard(self)
            self.app._chrome_dirty = True

    def live(self):
        return (not self.stop.is_set() and self.handle and self.proc.poll() is None
                and not getattr(self.app,"_closed",False) and not (self.cancel and self.cancel())
                and options(self.app.settings) == self.cfg)

    def approve(self, category):
        if self.cfg["mode"] == "Automatic":
            return True
        if self.cfg["mode"] != "AI Adaptive":
            return False
        if self.model != self.app.settings.get("model_name","") or self.endpoint != self.app.settings.get("server_url",""):
            return False
        try:
            return adaptive(self.app._get_client(), self.model, category, self.attempts)
        except Exception:
            return False

    def scan_current(self):
        if self.linux:
            import linux_dialog
            return linux_dialog.query(self.handle)
        return scan(self.handle)

    def can_park(self):
        if not self.unresolved or self.cfg["mode"] not in ("Automatic", "AI Adaptive"):
            return False
        now = time.monotonic()
        stale = {d for d, at in self.unresolved.items() if now-at >= 5}
        if not stale:
            return False
        if self.linux:
            # Only park on a fresh observation. Never wait on D-Bus in the
            # command timeout / cancellation loop.
            return bool(self.live() and now-self.checked_at < 1.5 and stale.intersection(self.current))
        with self.gate:
            return (self.live() and options(self.app.settings) == self.cfg
                    and bool(stale.intersection(scan(self.handle))))

    def tick(self, now):
        if not self.live():
            return False
        current = self.scan_current()
        with self.gate:
            if not self.live():
                return False
            self.checked_at = time.monotonic()
            if self.current != current:
                self.app._chrome_dirty = True
            self.current = current
            cpu = self.cpu(self.handle)
        if cpu is not None and (self.previous_cpu is None or cpu-self.previous_cpu >= .10):
            self.previous_cpu = cpu
            self.last = now
        if self.warned and now-self.last < self.cfg["quiet"]:
            self.warned = False
            self.event("Command activity resumed.", False)
        if self.check:
            dialog, at = self.check
            if dialog is not None and dialog not in current:
                self.event("Dialog closed. Waiting for command activity.", False)
                self.check = (None, at)
            if dialog is None:
                if self.last >= at:
                    self.event("Command activity resumed after OK.", False)
                    self.check = None
                elif now-at >= self.cfg["quiet"]:
                    self.event("No progress confirmed after OK. Check the command.")
                    self.check = None
            elif self.check == (dialog, at) and now-at > 5:
                self.event("Dialog still open after OK. Needs attention.")
                self.check = None
        if not current and not self.warned and now-self.last >= self.cfg["quiet"]:
            self.warned = True
            self.event("No output or measurable CPU activity. Command left running.")
        self.pending = {d:self.pending.get(d, now) for d in current}
        for d, since in list(self.pending.items()):
            if since is None or now-since < self.cfg["delay"]:
                continue
            self.pending[d] = None
            category = classify(d)
            signature = (d.title, d.text)
            if not category or self.cfg["mode"] == "Monitor" or len(current) != 1:
                self.event((category or "Unrecognized or sensitive dialog")+" needs attention. No action taken.")
                continue
            if signature in self.seen or self.attempts >= self.cfg["limit"]:
                self.event("Repeated error or action limit reached. Needs attention.")
                continue
            if not self.approve(category):
                self.event(category+" needs attention. Automatic acknowledgement declined.")
                continue
            with self.gate:
                if not self.live() or options(self.app.settings) != self.cfg:
                    return False
                if self.linux:
                    import linux_dialog
                    self.seen.add(signature)
                    self.attempts += 1
                    try:
                        success = linux_dialog.query(self.handle, d, self.live)
                    except Exception:
                        self.event("OK delivery uncertain. Verify the command result.")
                        self.check = (d, now)
                        continue
                    if success:
                        self.event(category+" reported. Sent OK. Verify the command result.")
                        self.check = (d, now)
                    else:
                        self.event("Dialog changed or action unavailable. Check manually.")
                    continue
                if scan(self.handle) != [d] or not self.live() or owned(d.ok, self.handle) != d.pid:
                    self.event("Dialog changed during review. No action taken.")
                    continue
                self.seen.add(signature)
                self.attempts += 1
                try:
                    send(d.ok, 0x00F5, timeout=350)  # BM_CLICK, never simulated keyboard input
                    self.event(category+" reported. Sent OK. Verify the command result.")
                except TimeoutError:
                    self.event(category+" reported. OK delivery uncertain. Verify the result.")
                self.check = (d, now)
        # Only escalate after review finishes. A slow model or a quiet
        # process alone must never transfer ownership.
        self.unresolved = {d:self.unresolved.get(d, time.monotonic()) for d in current
                           if self.pending.get(d) is None and not self.check}
        return True

    def run(self):
        try:
            while not self.stop.wait(1):
                if not self.tick(time.monotonic()):
                    break
        except Exception:
            self.event("Monitoring unavailable. Check the command manually.")
        finally:
            self.close()


def start(app, proc, handle, chat, label, cpu, cancel=None):
    if not supported() or options(getattr(app, "settings", {}))["mode"] == "Off":
        return
    try:
        if LINUX:
            import linux_dialog
            if not linux_dialog.owned(proc.pid, proc.pid):
                return
            handle, cpu = proc.pid, linux_dialog.cpu
        watch = Watch(app, proc, handle, chat, label, cpu, cancel)
        watch.linux = LINUX
        if not watch.handle:
            watch.event("Process ownership unavailable. Monitoring skipped.", False)
            return
        with LOCK:
            ACTIVE.add(watch)
            app._chrome_dirty = True
        threading.Thread(target=turns.carry(watch.run), name="DeskPilot-dialog-"+str(proc.pid), daemon=True).start()
        return watch
    except Exception:
        return


def state(app, chat):
    with LOCK:
        rows = [r for owner,cid,r in reversed(HISTORY) if owner is app and cid == chat][:30]
        active = [v for v in ACTIVE if v.app is app and v.chat == chat]
    platform = "Windows"
    if LINUX:
        import linux_dialog
        platform = linux_dialog.session()
    return dict(cfg=options(app.settings), supported=supported(), linux=LINUX, platform=platform, rows=rows,
                running=len(active), dialogs=sum(len(v.current) for v in active))

def preview(app, chat):
    """On-demand local preview only. Never fall back to capturing the desktop."""
    if LINUX:
        return {"error":"Dialog image previews are unavailable on Linux."}
    import base64
    import io
    if not options(app.settings)["preview"]:
        return {"error":"Enable local previews first."}
    with LOCK:
        candidates = [(v,d) for v in ACTIVE if v.app is app and v.chat == chat
                      for d in v.current if classify(d)]
    if len(candidates) != 1:
        return {"error":"Preview requires one recognized error in the current chat."}
    watch, d = candidates[0]
    try:
        from PIL import ImageGrab
        with watch.gate:
            if not watch.live() or inspect_window(d.hwnd, watch.handle) != d:
                return {"error":"The dialog changed."}
        image = ImageGrab.grab(window=d.hwnd)
        with watch.gate:
            if not watch.live() or inspect_window(d.hwnd, watch.handle) != d or app.current_chat_id != chat:
                return {"error":"The dialog changed."}
        image.thumbnail((760, 480))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return dict(image="data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode("ascii"))
    except Exception:
        return {"error":"Dialog preview unavailable."}
