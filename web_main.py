# -*- coding: utf-8 -*-
r"""DeskPilot (web) - the Tk main window replaced by a WebView2 window.

RUN IT:  py -3 web_main.py
         py -3 web_main.py --tk     (the unchanged Tk UI, for A/B comparison)

THE DESIGN, IN ONE PARAGRAPH
DeskpilotApp is subclassed, not rewritten. `_init_state()` (verified UI-free) runs
unchanged, so the agentic loop, tool execution, compaction, MCP, settings and chat store
are the SAME CODE the Tk app uses - including the 973-line `_chat_worker_inner` that a
from-scratch port would have had to reproduce and get subtly wrong. `_init_ui()` is
replaced: the app's real MarkdownStream renders into a TranscriptBuffer that has been
validated operation-by-operation against a real tk.Text, that buffer becomes HTML, and a
pump thread drains the app's existing `_ui_queue` on the same 50 ms cadence Tk used.

WHY A PUMP THREAD
`webview.start()` must own the OS main thread (webview/__init__.py raises otherwise), so
the thread that renders can no longer BE the main thread. The app never depended on that
identity - every worker->UI call already goes through `_ui_queue`, drained by
`_poll_ui_queue`. The three places that DID compare against `threading.main_thread()` are
fixed in deskpilot.py itself via `_ui_thread()`, because two of them (the clipboard
tools) would otherwise deadlock for 10 s and report "no clipboard access".

WHAT IS NOT PORTED YET, AND SAYS SO
Anything that opens a real Tk window (the ⇌ prompt editor, the skills manager, the file
workspace browser) is reported through the toast rather than silently doing nothing.
"""
from contextlib import contextmanager
import json
import desktop_runtime as runtime
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app                      # noqa: E402
import cache_probe
import one_window
import temp_files
import connection
import turns
from transcript_buffer import TranscriptBuffer   # noqa: E402
from transcript_html import HtmlRenderer     # noqa: E402
from web_dialogs import (EditClipboard, with_edit_menu, with_font, DialogRouter, FileDialogRouter, SimpleDialogRouter,  # noqa: E402
                         _win_clipboard_get, _win_clipboard_set)
from web_shim import (AfterScheduler, ComboShim, EntryShim, FrameShim,   # noqa: E402
                      ListboxShim, RootShim, VarShim, WidgetShim)

try:
    import webview
except Exception:                                  # pragma: no cover
    webview = None

PUSH_INTERVAL = 0.05       # 20 Hz; the Phase 1 spike measured this as well in budget


def _resource_dir() -> Path:
    """Where the shell's own data files live.

    Frozen (PyInstaller onedir): the entry script is compiled into PYZ-00.pyz, so
    ``__file__`` is NOT a folder containing web_ui.html - the html ships as --add-data
    at the bundle root, which is ``sys._MEIPASS``. Reading it from HERE would make the
    shipped exe print "missing ...web_ui.html" and exit 2: a build that packages
    cleanly and does not start. Source runs keep using the script folder.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else HERE


UI_HTML = _resource_dir() / "web_ui.html"

# Widget names the Tk build assigns in _build_ui*, measured from the source
# (dev_scripts/_widgets.py). The web shell gives each one an equivalent so the ~120
# existing call sites keep working; a name missing here raises AttributeError loudly
# instead of silently no-oping.
_LABELS = ("ctx_top_label", "temp_top_label", "top_model_label",
           "project_top_label", "speed_label", "status_label",
           "chat_search_results")
_BUTTONS = ("send_btn", "revert_btn", "tts_btn", "mic_btn")
_CHECKS = ("prompt_check", "studio_check")


# What a step usually needs. Keep going says which of these cannot run while the user is away.
KEEP_TOOLS = ("write_local_file", "edit_local_file", "run_shell", "run_background", "todo_write", "memory_note")


class WebApp(app.DeskpilotApp):
    """DeskpilotApp with the web shell swapped in."""
    _web_composer = True
    _question_lock = threading.Lock()           # the page shows one question at a time

    # Agent-team Batch D: this shell shows an agent's permission request as a card in the Agents
    # tab (the user answers it there), so a background agent never opens a modal here.
    AGENT_PERMISSION_CARDS = True
    # v1.2.161: Markdown tables render as a real <table> here (transcript_html._table_html), so
    # MarkdownStream keeps each row on one grid line instead of wrapping cells to the window.
    HTML_TABLES = True

    def __init__(self) -> None:
        self._win = None
        self._chrome_dirty = True
        self._last_payload = ""
        self._pump: Optional[threading.Thread] = None
        self._pump_stop = threading.Event()
        self._dialogs: Optional[DialogRouter] = None
        self._toasts: List[dict] = []
        self._toast_lock = threading.Lock()      # v1.2.164: see _queue_toasts
        self._push_resend = False                # v1.2.164: last push failed - send html again
        self._push_fails = 0
        self._push_retry_at = 0.0
        super().__init__()

    # ── the replaced half of __init__ ─────────────────────────────────────
    def _init_ui(self) -> None:
        """No Tk. Buffer + shims + pump, doing what Tk's _init_ui does."""
        # ── the transcript: the app's real renderer, writing into a buffer ──
        self.chat_text = TranscriptBuffer(app=self)
        self._configure_text_tags()          # the app's own tag table
        self._html = HtmlRenderer(self.chat_text.tag_map(), stream_boundaries=True)

        # ── widget equivalents ────────────────────────────────────────────
        # input_text is a second buffer, not a stub: send_message() reads it with
        # get("1.0","end-1c") and clears it with delete("1.0","end"), which is exactly
        # the API TranscriptBuffer implements and has been tested against real Tk.
        self.input_text = TranscriptBuffer(app=self)
        self._phrases_sent = 0
        self.chat_list = ListboxShim(self)
        self.chat_search = EntryShim(self)
        self.chat_search_hits = FrameShim("Frame", self)
        self.chat_search_results = WidgetShim("Label", self, "chat_search_results")
        self.chips_frame = FrameShim("Frame", self)
        self.pane = FrameShim("Panedwindow", self)
        self._perm_inner = FrameShim("Frame", self)
        self.sidebar = FrameShim("Frame", self)
        # Seed the shim's width from settings. Tk sets this in _init_ui (deskpilot.py:9926), which
        # the web build replaces, so without this line the shim reports its fallback and
        # on_close()/_set_sidebar_visible() - which persist int(self.sidebar.winfo_width()) - write
        # that fallback over the user's stored width on the first close, dragged or not.
        self.sidebar.configure(width=_safe_int(self.settings.get("sidebar_width"), 246))
        self.input_scroll = FrameShim("Frame", self)
        self.think_combo = ComboShim(self, str(self.settings.get("thinking_level",
                                                                "medium")))
        self.temp_combo = ComboShim(self, "")
        self.prompt_var = VarShim(self, bool(
            self.settings.get("custom_system_prompt_enabled", False)))
        self.studio_var = VarShim(self, False)
        for nm in _LABELS + _BUTTONS + _CHECKS:
            setattr(self, nm, WidgetShim(nm, self, nm))

        # ── dialogs + clipboard ───────────────────────────────────────────
        self._dialogs = DialogRouter(push=self._push_event)
        app.messagebox = self._dialogs               # type: ignore[assignment]
        app.simpledialog = SimpleDialogRouter(self._dialogs)  # type: ignore[assignment]
        # filedialog has 5 call sites (attach, export, three folder pickers). Patching
        # the module object covers all of them, including any added later.
        app.filedialog = FileDialogRouter(lambda: self._win)  # type: ignore[assignment]
        self.root_clipboard_set = _win_clipboard_set
        self.root_clipboard_get = _win_clipboard_get

        # ── root.after() -> the same queue the workers use ─────────────────
        # One thread touches state, exactly as in the Tk build.
        self._sched = AfterScheduler(fire=lambda fn: self._ui_queue.put(fn))
        self.root = RootShim(self._sched,
                             geometry=str(self.settings.get("window_geometry")
                                          or "1280x800+100+100"))
        self.root.title("%s — AI Desktop Assistant" % app.APP_NAME)
        self.root.minsize(960, 620)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Tell deskpilot which thread owns the UI BEFORE anything posts to it.
        self._pump = threading.Thread(target=self._pump_loop, daemon=True,
                                      name="dp-ui")
        app._UI_THREAD[0] = self._pump
        import productivity
        self._productivity = productivity.Desk(self)
        import model_lab
        self._lab = model_lab.Lab(self)
        import workflows
        self._flows = workflows.Manager(self)
        import recovery
        self._recovery = recovery.Session(self)
        self._pump.start()

        # ── the same startup sequence Tk's _init_ui runs ───────────────────
        if not self.chats["order"]:
            self.new_chat()
        else:
            self.chat_text.delete("1.0", "end")
            self._render_welcome()
            self._refresh_chat_list()
        self._recovery.resume()
        # Same restore Tk does at deskpilot.py:9925 - a collapsed sidebar stays collapsed
        # across restarts. save=False: this is applying stored state, not new user intent.
        if self.settings.get("sidebar_collapsed"):
            self._set_sidebar_visible(False, save=False)
        self._chrome_dirty = True
        self._start_hang_watchdog()
        self._refresh_ctx_topbar()
        self._mcp_connect_all()
        # Warm the spell dictionary NOW so the FIRST right-click of a session has
        # corrections. Off-thread; nothing here waits for it.
        self._ensure_spell_engine()
        print("[%s web] ready - transcript buffer + %d tag rules"
              % (app.APP_NAME, len(self.chat_text.tag_map())))

    def _ensure_spell_engine(self):
        """Start building the shared SpellChecker; return it, or None while loading.

        Built at STARTUP, the way Tk's _init_ui does it. My first version built it
        lazily on the first right-click, so that first click always came back with
        no suggestions - and the first click is exactly what the owner tried.
        ~23 MB and ~1.5 s, so it still never runs on the caller's thread; it just
        starts while the window is coming up.

        Honours settings["spellcheck_enabled"]: the web path ignored that toggle
        before, so turning Spell Check off in Settings changed nothing here.
        """
        if not self.settings.get("spellcheck_enabled"):
            # BEFORE the cached-engine return: the web path used to check this only
            # when nothing was built yet, so once warmed, turning Spell Check off in
            # Settings did nothing until restart. Tk checks it on every rescan.
            return None
        if getattr(self, "_web_spell_engine", None) is not None:
            return self._web_spell_engine
        if app.SpellChecker is None:
            self._web_spell_failed = True
            return None
        if getattr(self, "_web_spell_building", False) or \
           getattr(self, "_web_spell_failed", False):
            return None
        self._web_spell_building = True
        w = self

        def _build() -> None:
            try:
                # distance=1 for the reason the Tk build records: distance=2
                # costs ~2x and starts "correcting" short real words.
                w._web_spell_engine = app.SpellChecker(distance=1)
            except Exception as exc:
                # Permanent for the session - retrying per click is what hung the Tk
                # build in a frozen bundle without the wordlist - but LOUD: a silent
                # permanent failure looks identical to "no typos found", which is how
                # this bug hid. The page cannot surface it (it .catch()es silently).
                w._web_spell_failed = True
                print("[web] spellcheck engine unavailable: %s: %s"
                      % (type(exc).__name__, exc))
            finally:
                w._web_spell_building = False

        threading.Thread(target=_build, daemon=True).start()
        return None

    # ── the UI thread ─────────────────────────────────────────────────────
    def _pump_loop(self) -> None:
        """Drain _ui_queue at Tk's cadence, then push the view.

        Calls the real _poll_ui_queue so the heartbeat stamp the hang watchdog measures,
        the _main_activity name it reports, and the queue-depth metric all keep working.
        """
        next_push = 0.0
        while not self._pump_stop.is_set() and not self._closed:
            try:
                self._poll_ui_queue()
            except Exception:
                traceback.print_exc()
            now = time.monotonic()
            if now >= next_push:
                try:
                    self._push_view()
                except Exception as exc:
                    runtime.event("desktop.render_failed",exc)
                    traceback.print_exc()
                # A synchronous webview paint can exceed the entire frame interval.
                # Give queued input a chance to drain before rendering again.
                finished = time.monotonic()
                next_push = max(now + PUSH_INTERVAL, finished + min(.10, finished - now))
            time.sleep(0.005)
        # Drain whatever is left so a Stop-then-close does not lose the final render.
        try:
            self._poll_ui_queue()
        except Exception:
            pass

    # ── pushing state to JS ───────────────────────────────────────────────
    # v1.2.164: every change to the toast queue goes through these two, under one lock. The pump
    # takes and puts back, the bridge thread drains at boot and _push_event appends from any thread;
    # unlocked, a drain landing between the pump's take and its put-back could lose a toast or send
    # it twice. Capped, so a window that stays unreachable cannot grow the queue without end.
    def _queue_toasts(self, items: List[dict], front: bool = False) -> None:
        if not items:
            return
        with self._toast_lock:
            self._toasts = (list(items) + self._toasts) if front else (self._toasts + list(items))
            if len(self._toasts) > TOAST_QUEUE_MAX:
                # v1.2.165: a re-queued batch (front=True) is what a failed push owes the page,
                # so it is kept and the newest beyond the cap go; [-MAX:] dropped it first.
                self._toasts = (self._toasts[:TOAST_QUEUE_MAX] if front
                                else self._toasts[-TOAST_QUEUE_MAX:])

    def _take_toasts(self) -> List[dict]:
        with self._toast_lock:
            out, self._toasts = self._toasts, []
        return out

    def _push_event(self, kind: str, payload: Dict[str, Any]) -> None:
        """Send one event to the page. Safe from ANY thread, including the pump."""
        if self._win is None:
            if kind == "toast":
                self._queue_toasts([payload])
            return
        try:
            self._win.evaluate_js("window.dpEvent(%s)" % json.dumps(
                {"kind": kind, "payload": payload}, ensure_ascii=False, default=str))
        except Exception:
            # v1.2.164: a toast that did not get through waits for the next push instead of
            # vanishing (other events are state the next push carries anyway).
            if kind == "toast":
                self._queue_toasts([payload])

    @staticmethod
    def _queued_html(pending):
        # This tail is transient. Keep it out of Markdown, history and model input.
        from html import escape
        bubbles = []
        for text, files in pending:
            label = "\n".join([text] + ["📎 " + name for name in files]).strip() or "Attachment"
            bubbles.append('<div class="turn user pending-turn"><div class="user_hdr">You'
                           '<span class="queue-label">Queued</span></div>'
                           '<div class="body">' + escape(label) + '</div></div>')
        return "".join(bubbles)

    def _group_order(self) -> list:
        """The projects in the chat list, as the user dragged them. One that was never dragged past comes first, like a new chat."""
        chats, pins = self.chats["chats"], (self.settings.get("desktop_appearance") or {}).get("pins") or []
        ids = sorted((c for c in self.chats["order"] if c in chats), key=lambda c: c not in pins)
        here = dict.fromkeys(p for p in (chats[c].get("project") for c in ids) if p)
        own = self.settings.get("chat_group_order")
        own = [p for p in dict.fromkeys(p for p in own if isinstance(p, str)) if p in here] if isinstance(own, list) else []
        return [p for p in here if p not in own] + own

    def _push_view(self) -> None:
        if self._win is None:
            return
        now = time.monotonic()
        # v1.2.164: after a failed push, wait before trying again (0.1 s doubling to 2 s), so a
        # window that is hidden, closing or navigating is not hammered 20 times a second.
        if now < self._push_retry_at:
            return
        # v1.2.161: render only when the buffer changed (TranscriptBuffer.version), plus once a
        # second as a backstop for anything the counter cannot see (an embed whose props change
        # in place). An idle chat no longer re-renders the whole transcript 20 times a second.
        buf = self.chat_text
        ver = getattr(buf, "version", None)
        pending = self._productivity.pending_bubbles() if getattr(self, "_steer_queue", None) else ()
        key = (id(buf), ver, pending)
        resend = self._push_resend
        if (ver is not None and key == getattr(self, "_last_ver", None)
                and now - getattr(self, "_last_full", 0.0) < 1.0
                and getattr(self, "_last_body", None) is not None):
            if not self._chrome_dirty and not self._toasts and not resend:
                return
            body = self._last_body
        else:
            self._last_ver, self._last_full = key, now
            body = self._html.render(buf)
            if pending:
                body += self._queued_html(pending)
        if not self._chrome_dirty and body == getattr(self, "_last_body", None) \
                and not self._toasts and not resend:
            return
        previous = getattr(self, "_last_body", None)
        changed = resend or body != previous
        self._last_body = body
        chrome = self._chrome_state() if self._chrome_dirty else None
        if self._chrome_dirty:
            self._chrome_dirty = False
        toasts = self._take_toasts()
        payload: Dict[str, Any] = {}
        if changed:
            payload["html"] = body
            owner = getattr(self, "current_chat_id", None)
            if len(body) >= 16384 and owner:
                # Refer to the last acknowledged renderer output, never DOM
                # text. Sending the separator itself avoids UTF-16 offsets.
                seq = self._stream_seq = getattr(self, "_stream_seq", 0) + 1
                payload["frame"] = seq
                if not resend and getattr(self, "_stream_ack", None) == (owner, seq - 1) and previous:
                    for sep in sorted(("\n<!--dp-turn-->", "\n<!--dp-block-->"),
                                      key=previous.rfind, reverse=True):
                        at = previous.rfind(sep)
                        if at >= 8192 and body.startswith(previous[:at + len(sep)]):
                            del payload["html"]
                            payload.update(base=seq - 1, split=sep, tail=body[at:])
                            break
            self._stream_ack = None
        if chrome is not None:
            payload["chrome"] = chrome
        if toasts:
            payload["toasts"] = toasts
        if not payload:
            return
        try:
            # Inside the try (v1.2.164): if this raised outside it, the toasts taken above and the
            # chrome flag cleared above were lost. default=str means an odd value in a toast
            # becomes text rather than an exception.
            blob = json.dumps(payload, ensure_ascii=False, default=str)
            # v1.2.165: only STATE is deduplicated. A payload carrying toasts is an event: the
            # same message twice in a row is two notifications, and returning here after the
            # queue was drained lost the second one for good (owner's 1.2.164 audit, A-2).
            if blob == self._last_payload and not toasts:
                self._push_resend = False
                return
            ack = self._win.evaluate_js("window.dpUpdate(%s)" % blob)
            if "frame" in payload:
                if "base" in payload and ack != payload["frame"]:
                    # A reloaded page has no base. It rejected the entire
                    # packet before applying chrome or taking any toasts.
                    raise RuntimeError("Transcript base unavailable")
                if ack == payload["frame"]:
                    self._stream_ack = (owner, ack)
        except Exception:
            # v1.2.163: nothing reached the page, so nothing may count as sent - put it all back.
            # v1.2.164: the transcript is RESENT from the body already rendered, not re-rendered:
            # forgetting _last_body here made every retry re-render the whole chat.
            self._queue_toasts(toasts, front=True)
            if chrome is not None:
                self._chrome_dirty = True
            if changed:
                self._push_resend = True
            self._push_fails += 1
            self._push_retry_at = now + min(2.0, 0.1 * (2 ** min(self._push_fails - 1, 5)))
            return
        self._push_resend = False
        self._push_fails = 0
        self._push_retry_at = 0.0
        self._last_payload = blob

    # ── Tk repaint legs replaced by ONE dirty flag ────────────────────────
    # In the Tk build a Studio click repaints four widgets through these three
    # methods. The web shell has no such widgets: the toggle label, the chip colours
    # and the top-bar temperature are all DERIVED from _chrome_state(), which the pump
    # pushes at 20 Hz. Letting the Tk chain run here only made it re-enter itself -
    # WidgetShim.configure() marks chrome dirty, and _chrome_state() reads those very
    # shims back, so a repaint triggered during a repaint never settled (the "slow to
    # change" report, and the recursion the checkbox hit). One flag, one pass.
    def _sync_studio_check_from_mode(self, mode: str) -> None:
        self.studio_var.set(mode != "off")
        self._chrome_dirty = True

    def _refresh_perm_colors(self) -> None:
        self._chrome_dirty = True

    def _dictation_changed(self) -> None:
        self._on_chat_state_change()

    def _dictated(self, chat: str, text: str) -> None:
        """A phrase for the draft of the chat where dictation was started. The page has the drafts, and it answers when it has the words."""
        if chat and chat not in self.chats["chats"]:
            raise RuntimeError("the chat was deleted")
        self._phrases_sent += 1             # the same number again: the page has these words already
        event = "window.dpEvent(%s)" % json.dumps(dict(kind="dictated", payload=dict(cid=chat, text=text, n=self._phrases_sent)), ensure_ascii=False)
        for left in range(DICTATED_TRIES, 0, -1):
            try:
                if self._win.evaluate_js(event) is True:
                    return
            except Exception:                           # it is loading, or closing
                pass
            if left > 1:
                time.sleep(.25)
        raise RuntimeError("the window did not take the words: " + text)

    def _on_chat_state_change(self) -> None:
        """A chat's sidebar state (running / pending / finished) just changed.

        The base class calls this from the WORKER thread when a human-facing modal opens or closes.
        Setting one bool is the whole job and is atomic in CPython, which is why this does not marshal
        through _call(): the pump reads the flag on its next 20 Hz pass. _call() here would block the
        worker on the pump - and the pump is exactly what this signal is trying to reach.
        """
        self._chrome_dirty = True

    def _update_temp_topbar(self) -> None:
        self._chrome_dirty = True


    _THINK_CHOICES = ("default", "none", "low", "medium", "high", "xhigh")

    def _thinking_choice(self, chat: dict) -> str:
        value = (chat.get("thinking") if chat else
                 self._pending_thinking or self.settings.get("new_chat_thinking"))
        raw = str(value or "default").lower()
        if raw == "off":
            return "none"
        return raw if raw in self._THINK_CHOICES else "default"

    def _chrome_state(self) -> Dict[str, Any]:
        """Everything the side bar, top bar and input row display.

        Reads the app's REAL attributes (measured names: _ctx_used/_ctx_total,
        speed_label's configured text, think_combo.get()), so the numbers cannot drift
        from what the backend actually did.
        """
        chats: List[dict] = []
        # Use the app's OWN visible list. _refresh_chat_list() computes _chat_visible by
        # applying _chat_search_query() to the titles, and selection indices are rows of
        # THAT list. Iterating chats["order"] here instead (which I did first) meant the
        # app's filter never reached the page, so the browser had to re-implement it -
        # two filters over one list, disagreeing the moment either changed.
        visible = list(getattr(self, "_chat_visible", []) or [])
        if not visible:
            visible = list(self.chats.get("order", []))
        # `busy` is the chat on screen. The sidebar shows for every chat whether it works or waits for the user.
        busy = bool(self._busy)
        activity = self._productivity.status() if hasattr(self, "_productivity") else {}
        unread_chats = {x["cid"] for x in activity.get("replies", [])}
        for cid in visible:
            c = self.chats["chats"].get(cid) or {}
            chats.append({
                "id": cid,
                "title": c.get("title") or "Untitled",
                "project": c.get("project") or "",
                # v1.2.161: count the conversation, not the plumbing - tool results and system
                # notes made a two-question chat read "14 msgs".
                "msgs": sum(1 for m in (c.get("messages") or [])
                            if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                            and (m.get("content") or "") != ""),
                "running": self._turns.working(cid),
                "model": self._chat_connection(cid).get("model_name") or "",
                "pending": self._turns.working(cid) and self._turns.of(cid)._await_user > 0,
                "finished": cid in self._turns_unseen, "unread_reply": cid in unread_chats,
            })
        cur = self.current_chat_id
        chat = self.chats["chats"].get(cur) if cur else None
        chat, conn = chat or {}, self._conn_on_screen()
        total = self._ctx_total or 0
        used = self._ctx_used or 0
        # A chat-open sets _ctx_used = 0 - a fresh view has no usage yet - exactly as
        # in Tk. deskpilot.py:11862-11874 (v1.2.13 RE-RENDER) re-estimates from the
        # chat's own messages rather than presenting that zero as truth; do the same so
        # the web gauge cannot show '0' on a chat that is plainly 681 tokens deep.
        # ~1.6 ms on the largest chat, so per-push here is fine.
        if not used and chat.get("messages"):
            try:
                used = int(app._outgoing_prompt_tokens(chat["messages"],
                                                       self.settings, window=total) or 0)
            except Exception:
                pass
        pct = round(100.0 * used / total, 1) if total else 0
        return {
            "chats": chats,
            "productivity": activity,
            "workflow": self._flows.badge(cur) if hasattr(self, "_flows") else "",
            "routing": self._lab.status(cur) if hasattr(self, "_lab") else {},
            "current": cur,
            "task_progress":chat.get("task_progress") or {},
            "turn_memory":getattr(self,"_turn_memory",{}).get(cur) if not busy else None,
            "plan_limit_notice": app.plan.last_limit_notice,
            "plan_paused": getattr(self, "_plan_paused", {}),
            "endpoint_status": getattr(self, "_endpoint_status", "Unknown"),
            "permission_sections": self._permission_sections(),
            "busy": bool(self._busy),
            "title": chat.get("title") or "New Chat",
            "project": chat.get("project") or "",
            "model": conn.get("model_name") or "", "model_gone": connection.missing(conn),
            "model_own": bool(connection.choice(chat if cur else {"model": getattr(self, "_pending_model", None)})),
            # Which upstream provider answered the last turn (OpenRouter only). A router
            # maps one model id to many upstreams with different quantization and price,
            # so this is the only honest answer to "what am I actually running on".
            "served_by": getattr(self, "_served_by", "") or "",
            "server": conn.get("server_url") or "",
            # Both selectors must show a value the <select> actually contains. Reading
            # the raw chat field left them BLANK for every chat written by the Tk app or
            # predating those keys ("Default"/""/absent are not options in either list).
            # The app's own resolvers define what gets SENT - chat_temperature() always
            # returns a concrete number, and _sync_temp_combo maps blank -> TEMP_DEFAULT
            # - so mirroring them here shows the truth instead of an empty box.
            "thinking": self._thinking_choice(chat),
            "temperature": "%.1f" % app.chat_temperature(chat or {"temperature": self._pending_temperature
                if self._pending_temperature is not None else self.settings.get("new_chat_temperature", "")}),
            "studio": app.chat_studio_mode(chat or {"studio": getattr(
                self, "_pending_studio", None)}),
            "prompt_on": bool(self.settings.get("custom_system_prompt_enabled", False)),
            "ctx_pct": pct,
            "ctx_used": used,
            "ctx_window": total,
            "ctx_text": app.fmt_ctx_used(used, total) if hasattr(app, "fmt_ctx_used")
                        else "",
            # Which layer produced _ctx_total (override / /models / probe / refusal).
            "ctx_source": str(getattr(self, "_ctx_source", "") or ""),
            # The streaming label belongs to the running chat. Switching tabs
            # must never carry its measurements into another conversation.
            "speed": (str(self.speed_label.opts.get("text", ""))
                      if busy and cur and not getattr(self, "_compacting", None)
                      else app.saved_speed_readout(chat, self.settings)),
            "status": str(self.status_label.opts.get("text", "")),
            # After Pause the turn may finish. It is not being stopped then.
            "stopped": self._chat_stopped(cur or "") and (not self._turns.working(cur) or self._turns.of(cur)._stop_event.is_set()),
            "recovery": [c.get("id") for c in self._recovery.cards] if hasattr(self, "_recovery") else [],
            "live": [dict(r.now) for r in list(self.__dict__.get("_at_work", ()))],
            "perm": self.settings.get("tool_permissions", "ask"),
            "version": getattr(app, "VERSION_DISPLAY", app.VERSION),
            "ui_font_size": _font_int(self.settings, "ui_font_size", 12),
            "chat_font_size": _font_int(self.settings, "chat_font_size", 13),
            "attachments": [str(p) for p in (self._attachments or [])],
            "mic_on": bool(self._ear and self._ear.on()),
            "dictation": self._dictation_view(),
            "tts_on": bool(self.settings.get("tts_enabled", False)),
            "aloud": self._aloud_view(),
            "send_text": str(self.send_btn.opts.get("text", "Send")),
            "mcp": {s: len(v) for s, v in
                    (getattr(self, "_mcp_chip_state", {}) or {}).items()},
            "search_hits": getattr(self, "_search_hits", []) or [],
            "search_note": str(self.chat_search_results.opts.get("text", "")),
            # The query itself, from the app's accessor. The page must NOT keep its own
            # copy: _clear_chat_search() restores the placeholder on the Python side, and
            # a JS-side filter variable would keep filtering a list the app already
            # unfiltered. One owner for that state, and it is the app.
            "search_q": self._chat_search_query(),
            # Per-tool chip state. Computed in Python, not JS: the EFFECTIVE state
            # (Studio withholding, grants, stored level) is app logic and must not be
            # re-derived by the page.
            "tools": self._tool_chip_list(),
            # v1.2.173: the SAME reading the restore uses, so the box can never say "off"
            # while the tools are on (a non-dict snapshot used to read as checked)
            "tools_off": bool(self._tools_off_snapshot()),
            "reviews_off": self._reviews_off(self.current_chat_id),
            "keep": self._keep_view(self.current_chat_id),
            # v1.2.145: the strip folded down to its "Tools" heading (persisted)
            "tools_collapsed": bool(self.settings.get("tools_strip_collapsed")),
            # Sidebar visibility, from the app's own flag - see _set_sidebar_visible.
            "sidebar": bool(getattr(self, "_sidebar_visible", True)),
        # Tk persists the same key, so a width set in either build is remembered by both.
        "sidebar_width": _safe_int(self.settings.get("sidebar_width"), 246),
        # 0 = never dragged, so the page autosizes the composer to its content. The composer is
        # web-only (the Tk Text widget has a fixed row count), hence no Tk counterpart.
        "composer_height": _safe_int(self.settings.get("composer_height"), 0),
        # The inspector panel, from the same persisted-settings path as the width above.
        "inspector_left": bool(self.settings.get("inspector_left")),
        "wide_inspector": bool(self.settings.get("wide_inspector")),
        "reply_at": _reply_at(self.settings),
        "minimal_times": _minimal_times(self.settings),
        "panel_open": bool(self.settings.get("panel_open", False)),
        "panel_width": _clamp_panel_w(self.settings.get("panel_width")),
        "panel_tab": _clamp_panel_tab(self.settings.get("panel_tab")),
        "chats_grouped": bool(self.settings.get("chats_grouped", False)),
        "group_order": self._group_order(),
        "panel_files": self._panel_files(chat),
        # C14: the command log. Previews only, capped, no output bodies - this dict is rebuilt
        # whenever chrome is dirty, including mid-stream.
        "panel_shell": self._panel_shell(chat),
        "release_check": self._release_activity(),
        "panel_reads": self._visible_reads(),
        "panel_commands": self._visible_commands(),
        # Batch 10 (A4): the LIVE background commands for this conversation, kept apart from
        # panel_shell on purpose. That one is a historical log rebuilt from stored messages;
        # this is a registry of OS processes whose state changes on its own. Merging them
        # would give one list two meanings and two id spaces.
        "panel_bg": self._bg_rows(self.current_chat_id or ""),
        "dialog_watch": app.dialogs.state(self, self.current_chat_id or ""),
        # Batch 11: the LIVE tab. Counts and one-line summaries only - NEVER output bytes, for the
        # same reason as panel_agents below: this dict is rebuilt and serialised on every push at up
        # to 20 Hz, including mid-stream. The tail itself is fetched as a delta by
        # panel_live_output, and only while the tab is visible.
        "panel_live": self._live_rows(self.current_chat_id or ""),
        # Batch 8 (A3): subagent runs. Previews and counts only - the report body
        # is fetched on click, because this dict is rebuilt mid-stream at 20 Hz and
        # a report can be several KB (the same split C14 and the Plan tab use).
        # v1.2.183: reviews of the main model's own edits first - they belong to no hired agent
        "panel_agents": self._mr_panel_rows(self.current_chat_id or "") + self._panel_agents(chat),
        # Agent-team Batch D: D2's off switch, shown in the Agents tab header.
        "agent_autowake": bool(self.settings.get("agent_autowake", True)),
        "panel_revertable": len(self._revertable_turns(chat)),
        # Batch 7 (A1 + A2). Read through _plan_chat_view(), NOT current_chat(): a
        # Plan toggle clicked on the welcome screen has no chat to live on yet, and
        # a toggle that paints off while the pending value is on is the same lie the
        # Studio chips were fixed for in v1.1.77.
        "plan": bool(app.chat_plan(self._plan_chat_view())),
        "todos": app.todos_of(chat),
        # The plan BODY stays out of chrome on purpose: this dict is rebuilt whenever
        # chrome is dirty, including mid-stream at 20 Hz, and a plan can be 20 KB. The
        # page gets its size here and fetches the text with panel_plan() when the tab
        # is actually shown - the same split C14 uses for command output.
        "plan_chars": len(app.plan_doc_of(chat)),
        "plan_title": (app.plan_doc_of(chat).split("\n", 1)[0].lstrip("# ").strip()
                       [:120] if app.plan_doc_of(chat) else ""),
        # Batch 2 (M1') computes this every model step; batch 4 finally shows it. Empty until
        # a turn has run, which the Context tab renders as a note rather than a zero-filled bar.
        "ctx_segments": dict(getattr(self, "_ctx_segments", {}) or {}),
        # The Context tab's "Compacts in" figure: tokens until the auto-compaction threshold.
        # Read from settings here rather than hardcoded in the page, so changing the setting moves
        # the number instead of desyncing it from what the app will actually do.
        "ctx_compact_pct": _clamp_compact_pct(self.settings.get("compaction_threshold")),
        }

    def _chip_tip(self, name: str) -> str:
        """Tooltip for one chip: the tool's own text, with the reason prepended when
        a mode is refusing it.

        Composed here rather than in JS because the page must not re-derive
        capability - it cannot see the allow-list, and a JS-side guess would drift
        the first time the list changes.
        """
        tip = self._tool_tip_text(name)[:400]
        if app.plan_tool_blocked(self._plan_chat_view(), name):
            return "\U0001F4CB Plan mode refuses this tool until the plan is approved. " + tip
        return tip

    def _permission_sections(self):
        """Group the effective states without changing the tool list sent to models."""
        groups = {
            "Files": "list_directory search_files read_local_file write_local_file edit_local_file read_archive",
            "Web": "searxng_search exa_search firecrawl_scrape fetch_url",
            "Run": "run_javascript run_shell run_background processes",
            "Media": "generate_local_image capture_screen get_clipboard_text set_clipboard transcribe_audio",
            "Memory": "list_skills load_skill search_chats remember read_ledger search_memory set_project memory_note",
            "Agents": "delegate_task check_agents stop_agent message_agent apply_agent_changes team_notes ask_expert ask_user_question write_plan exit_plan_mode todo_write",
            "MCP": "list_mcp_resources read_mcp_resource list_mcp_prompts get_mcp_prompt",
        }
        index = {n: label for label, names in groups.items() for n in names.split()}
        sections = {label: [] for label in groups}
        plan, studio = self._plan_chat_view(), self._studio_chat_view()
        grants = app.studio_tool_grants(self.current_chat())
        hide = self.settings.get("studio_tools_off", True)
        def row(name, label):
            reason = ""
            if app.plan_tool_blocked(plan, name):
                reason = "Plan"
            elif app.studio_tool_withheld(studio, name, hide):
                reason = "Studio"
            elif self._studio_active() and hide and name in grants:
                reason = "Granted"
            state = self._tool_chip_state(name)
            if self._perm_get(name) == "off":
                state = "off"
            return {"name": name, "label": label, "state": state, "mode": reason,
                    "stored": self._perm_get(name)}
        for name, _ in app.TOOLS:
            sections.setdefault(index.get(name, "Other"), []).append(row(name, name.replace("_", " ").capitalize()))
        for name, (server, raw) in list((getattr(self, "_mcp_tool_map", {}) or {}).items()):
            sections.setdefault("MCP / " + server, []).append(row(name, raw))
        return sections

    def _keep_form(self, cid) -> dict:
        """What the window of Keep going starts with. The notes are what the user should know before going away."""
        names, notes = dict(app.TOOLS), []
        states = [(names.get(n, n), self._tool_state(n)) for n in KEEP_TOOLS]
        for state, words in (("ask", "These tools ask first, so they won't run while you're away: %s. Set them to Always if it should use them."),
                             ("off", "These tools are off: %s. Turn them on if it should use them.")):
            found = [name for name, s in states if s == state]
            if found:
                notes.append(words % ", ".join(found))
        if self._reviews_off(cid):
            notes.append("Reviews are off in this chat, so it goes from step to step without a review.")
        conn = self._conn_on_screen()
        if not app.plan.is_plan(conn.get("server_url")) and not app.is_local_endpoint(conn.get("server_url")):
            notes.append("This connection may charge for every request. Only the time limit holds back the costs.")
        if self._awake.problem():
            notes.append(self._awake.problem())
        return dict(hours=_keep_hours(self.settings.get("keep_hours")), notes=notes)

    def _tool_chip_list(self) -> List[dict]:
        """One row per chip: name, display label, effective state, tip.

        Built-ins come from TOOLS (the ordered (name, icon) list) and MCP tools from the
        app's discovered map, which is what the Tk bar draws. Ordering matters: the
        user's muscle memory is positional.
        """
        out: List[dict] = []
        # v1.2.145: built-in groups (app.TOOL_GROUPS) fold like an MCP server. The header sits where
        # the group's first member would be; members follow it only when the group is unfolded.
        pretty_of = dict(app.TOOLS)
        grouped = {}
        for key, icon, glabel, members in getattr(app, "TOOL_GROUPS", ()):
            for m in members:
                if m in pretty_of:
                    grouped[m] = (key, icon, glabel, tuple(x for x in members if x in pretty_of))
        open_groups = set(self._tool_groups_expanded())
        done_groups = set()
        for name, pretty in app.TOOLS:
            g = grouped.get(name)
            if g is not None:
                key, icon, glabel, members = g
                if key in done_groups:
                    continue
                done_groups.add(key)
                states = {self._tool_chip_state(n) for n in members}
                unanimous = len(states) == 1
                open_ = key in open_groups
                out.append({
                    "name": "tool_group:%s" % key,
                    "label": "%s (%d)" % (glabel, len(members)),
                    "icon": icon,
                    "state": "mixed" if not unanimous else next(iter(states)),
                    "unanimous": unanimous,
                    "tip": self._tool_group_tip(glabel, members, open_),
                    "mcp": False,
                    "group": True,
                    "builtin": True,
                    "server": key,
                    "count": len(members),
                    "expanded": open_,
                })
                if open_:
                    for n in members:
                        out.append({"name": n, "label": pretty_of[n], "icon": "",
                                    "state": self._tool_chip_state(n), "tip": self._chip_tip(n),
                                    "mcp": False, "member_of": key})
                continue
            out.append({
                "name": name,
                "label": pretty,
                "icon": "",
                "state": self._tool_chip_state(name),
                "tip": self._chip_tip(name),
                "mcp": False,
            })
        # MCP tools collapse under ONE header per server, the way the Tk bar does it
        # (_mcp_rebuild_permissions_bar). A freshly connected 21-tool Playwright server was taking
        # four rows of the strip before the owner had asked to see any of them.
        #
        # The expanded set is the app's own persisted `mcp_bar_expanded`, NOT a web-only key: the Tk
        # bar reads the same list, so a server expanded in one UI is expanded in the other instead of
        # the two drifting. Default is collapsed, which is that setting's existing semantics (it lists
        # EXPANDED servers, so a never-seen server starts folded).
        #
        # Collapsed members are absent from the CHIP LIST only. They stay in `_mcp_tool_map`, stay in
        # the request's tools array and keep their stored permission - folding is presentation, and a
        # UI that silently withdrew tools from the model would be changing behaviour, not tidying up.
        by_server: Dict[str, list] = {}
        for name in (getattr(self, "_mcp_tool_map", {}) or {}):
            _srv, raw = self._mcp_tool_map[name]
            by_server.setdefault(_srv, []).append((name, raw))
        expanded = set(self._mcp_expanded_cfg())
        for server, group in by_server.items():
            open_ = server in expanded
            states = {self._tool_chip_state(n) for n, _ in group}
            unanimous = len(states) == 1
            out.append({
                "name": "mcp_group:%s" % server,
                "label": "%s (%d)" % (server, len(group)),
                "icon": "🔌",
                # The header is not itself a permission. It reports the group's AGREEMENT: the shared
                # level when every tool has one, else "mixed". Reporting "ask" for a mixed group was
                # the first version and it is indistinguishable from "every tool asks" - a different
                # fact, and the one the owner reads straight off the colour.
                "state": (next(iter(states)) if unanimous else "mixed"),
                "unanimous": unanimous,
                "tip": self._mcp_group_tip(server, group, open_, states, unanimous),
                "mcp": True,
                "group": True,
                "server": server,
                "count": len(group),
                "expanded": open_,
            })
            if not open_:
                continue
            for name, raw in group:
                out.append({
                    "name": name,
                    "label": "%s (%s)" % (raw, server),
                    "icon": "",
                    "state": self._tool_chip_state(name),
                    "tip": self._tool_tip_text(name)[:400],
                    "mcp": True,
                    # The flag stays; the CSS rule that read it is gone. `.tb-chip.mcp{color:accent}`
                    # sat after .allow/.ask/.off at the same specificity, so every MCP chip computed to
                    # the same blue whatever its permission: clicking worked, the colour never moved,
                    # and the owner reasonably read the chips as dead (2026-11-11). A chip's colour is
                    # its permission and nothing else - identity is what the class is for, not paint.
                })
        return out

    def _tool_groups_expanded(self) -> list:
        """v1.2.145: the built-in groups the user has unfolded (persisted). Junk is ignored."""
        v = (self.settings or {}).get("tool_groups_expanded")
        return [str(x) for x in v if isinstance(x, str)] if isinstance(v, list) else []

    def _tool_group_members(self, key: str) -> list:
        """The member tool names of one built-in group, [] for an unknown key."""
        names = {n for n, _p in app.TOOLS}
        for k, _i, _l, members in getattr(app, "TOOL_GROUPS", ()):
            if k == key:
                return [m for m in members if m in names]
        return []

    def _tool_group_tip(self, label: str, members, open_: bool) -> str:
        """Header tooltip for a built-in group: its tools by their chip names, and both controls."""
        pretty = dict(app.TOOLS)
        shown = ", ".join(" ".join(pretty.get(m, m).split()[1:]) or m for m in members)
        return ("%s: %s.\nClick the name to set all of them (allow → ask → off); "
                "shift-click undoes that. %s"
                % (label, shown, "Click ▾ to fold them." if open_ else
                   "Click ▸ to unfold and set them one by one."))

    def _mcp_group_tip(self, server: str, group, open_: bool,
                       states=None, unanimous: bool = True) -> str:
        """Header tooltip: which tools a server offers, so a folded server is not opaque.

        Names only, matching the Tk bar's deliberate choice - 21 descriptions in a hover tip are
        unreadable, and each tool chip carries its own description once expanded.
        """
        raws = [r for _, r in group]
        shown = ", ".join(raws[:12]) + (" \u2026 (+%d more)" % (len(raws) - 12)
                                        if len(raws) > 12 else "")
        mix = ("all %s" % next(iter(states)) if unanimous
               else "mixed: " + "/".join(sorted(states or ())))
        return ("MCP server: %s\n%d tool(s) - %s\n%s\n\n"
                "click the name  -> set ALL %d tools at once (allow \u2192 ask \u2192 off)\n"
                "shift-click     -> undo that, back to each tool's own permission\n"
                "click the arrow -> %s the list\n"
                "or expand and click one tool to set just that one"
                % (server, len(raws), mix, shown, len(raws),
                   "collapse" if open_ else "expand"))

    # ── overrides for things a buffer cannot do ───────────────────────────
    def _tools_off_snapshot(self) -> Optional[dict]:
        """The saved per-tool permission map, kept ONLY while 'Tools off' is checked.

        Stored in settings under its own key rather than in a JS variable: the page can
        reload (WebView2 does), the app can restart, and an unchecked box after a
        restart would otherwise silently re-allow tools the user had turned off. A
        JS-only snapshot was my first version and it loses the user's real per-tool
        mix - 16 allow / 13 ask on a default install - the moment the page reloads.
        """
        snap = self.settings.get("tools_off_snapshot")
        return snap if isinstance(snap, dict) else None

    def _set_all_tools_off(self) -> None:
        """Check 'Tools off': snapshot every per-tool permission, then set all to off.

        Snapshot BEFORE writing off, so unchecking restores the exact mix the user had
        (allow/ask/off per tool), not a blanket default.
        """
        cur = dict(self.settings.get("tool_permissions") or {})
        for name in list(app.DEFAULT_PERMS) + [n for n in cur if n not in app.DEFAULT_PERMS]:
            cur.setdefault(name, app.DEFAULT_PERMS.get(name, "ask"))
        self.settings["tools_off_snapshot"] = dict(cur)
        self.settings["tool_permissions"] = {n: "off" for n in cur}
        app.save_settings(self.settings)
        self._set_status("🔐 All tools off — uncheck to restore each tool's previous permission")
        self._chrome_dirty = True

    def _restore_tools_snapshot(self) -> None:
        """Uncheck 'Tools off': put every tool back to the snapshot taken when checked."""
        snap = self._tools_off_snapshot()
        if snap:
            self.settings["tool_permissions"] = dict(snap)
        self.settings.pop("tools_off_snapshot", None)
        app.save_settings(self.settings)
        self._set_status("🔐 Tools restored to their previous per-tool permissions")
        self._chrome_dirty = True

    def _tool_chip_state(self, name: str) -> str:
        """The EFFECTIVE state a chip must show, not the stored permission.

        Studio withholding makes a stored-'always' tool unavailable, so painting from
        _perm_get() alone would show green for a tool the model never receives. This
        mirrors _studio_chip_fg() exactly: red wins, then a Studio grant shows allow,
        then the stored level.
        """
        try:
            # Batch 7: plan mode greys a tool out too. The schemas are still SENT (the
            # KV prefix must not move), so this is the only place the user learns the
            # tool will be refused - and the execution wall in deskpilot.py is what
            # makes the grey true rather than decorative.
            if app.plan_tool_blocked(self._plan_chat_view(), name):
                return "off"
        except Exception:
            pass
        return self._tool_state(name)

    def _tool_state(self, name: str) -> str:
        """The same without plan mode."""
        try:
            if app.studio_tool_withheld(self._studio_chat_view(), name,
                                        self.settings.get("studio_tools_off", True)):
                return "off"
            if self._studio_active() and name in app.studio_tool_grants(self.current_chat()):
                return "allow"
        except Exception:
            pass
        return self._perm_get(name)

    def _mcp_rebuild_permissions_bar(self) -> None:
        """The MCP tool chips are drawn by the page from chrome state, not in Tk.

        WHY AN OVERRIDE WAS NEEDED. An earlier test asserted "every widget NAME the Tk
        build assigns has an equivalent" and passed - and the app crashed anyway,
        because this method does `tk.Label(inner, ...)` with my FrameShim as the parent,
        and tkinter reaches for master.tk. Names were covered; CONSTRUCTION was not.
        dev_scripts/_builders.py now enumerates every method that builds a Tk widget
        outside the build path, and each is handled here rather than discovered later.

        All the state the Tk chips show already exists on self (_mcp_tool_map,
        _mcp_is_collapsed), so the web version just publishes it into chrome.
        """
        try:
            state: Dict[str, list] = {}
            for name, pair in (getattr(self, "_mcp_tool_map", {}) or {}).items():
                state.setdefault(pair[0], []).append(name)
            self._mcp_chip_state = state
        except Exception:
            self._mcp_chip_state = {}
        self._chrome_dirty = True

    def _ask_permission_modal(self, name: str, args: dict,
                              decision: Optional[dict] = None) -> bool:
        """Allow / Always allow / Deny, asked in the page.

        Same contract as the Tk modal: blocks the WORKER thread (never the pump),
        returns a bool, defaults to REFUSAL on Stop or timeout, and shows the same
        _permission_preview() text so what the user approves is what actually runs.

        `decision` is the out-parameter the Tk modal also honours: a three-button dialog
        returns a string, which is turned back into bool + decision["always"] here so the
        shared caller in deskpilot.py stays unchanged.
        """
        try:
            preview = self._permission_preview(name, args)
        except Exception:
            preview = json.dumps(args, ensure_ascii=False, default=str)[:4000]
        # Agent-team Batch B: bound on THIS thread. On a background agent's thread the prompt is
        # cancelled by that agent's own cancel event, NOT by the lead's Stop (D1), and the title
        # names the agent so the user knows who is asking.
        # getattr: a host without the Batch B helpers (test doubles) keeps the old rule.
        _pcf = getattr(self, "_perm_cancel_fn", None)
        _cancelled = _pcf() if callable(_pcf) else (
            lambda stop=self._stop_event: bool(self._closed or stop.is_set()))
        _ptp = getattr(self, "_perm_title_prefix", None)
        _who = (_ptp() if callable(_ptp) else "") or self._asking_chat() or "Deskpilot"
        if _cancelled():
            return False
        if self._dialogs is None or self._win is None:
            return False          # nothing to ask in: refuse, never assume
        # askpermission returns "always" / "allow" / None. bool("allow") and bool("always")
        # are both True and None is the refusal, so the grant test is just truthiness - but
        # the empty string is falsy too, which is why the answer is normalised rather than
        # trusted.
        self._await_user_begin()      # C12: THIS is the override the web build actually calls
        try:
            with self._one_question(_cancelled, self._patience(self._run_chat_id)) as mine:
                v = mine and self._dialogs.askpermission(
                    "%s wants to run the tool: %s" % (_who, name), preview,
                    _cancel=_cancelled)
        finally:
            self._await_user_end()
        choice = str(v or "").strip().lower()
        if decision is not None:
            try:
                decision["always"] = (choice == "always")
                # Same distinction as the Tk modal. askpermission returns None for BOTH a cancel
                # and a timeout, and cancel is wired to (closed or stop_event) - so an empty answer
                # with the turn still live can only mean nobody answered in time. Report it as such
                # rather than letting the caller call it a denial. Nothing is granted either way.
                if not choice and not _cancelled():
                    decision["timeout"] = True
            except Exception:
                pass
        return choice in ("always", "allow", "yes", "true")

    def _asking_chat(self, always=False) -> str:
        """The chat that a question comes from, unless it is the one on screen."""
        if not always and self._viewing_run_chat():
            return ""
        return "The chat \u201c%s\u201d" % ((self.chats["chats"].get(self._run_chat_id) or {}).get("title") or "Untitled")

    def _patience(self, *chats):
        """How long a question of these chats waits for the user, or None: with Keep going they are away. A chat that such a run has
        just left counts too, because the run waits for its turn."""
        away = {c for on in list(self._keeping) for c in (on, (self._keep_run(on) or {}).get("after"))}
        return app.keep.ANSWER_S if away.intersection(chats) else None

    @contextmanager
    def _one_question(self, cancelled, most=None):
        """Several chats can have a question. The page shows one at a time, so the others wait, `most` seconds. False: stopped
        meanwhile, or too long."""
        until = most and time.monotonic() + most
        while not self._question_lock.acquire(timeout=.1):
            if cancelled() or until and time.monotonic() > until:
                yield False
                return
        try:
            yield not cancelled()
        finally:
            self._question_lock.release()

    def _ask_user_question_dialog(self, question: str, options):
        """Ask the user a question in the page (A9). Blocks the worker, never the pump.

        None means "no answer" - dismissed, Stop, closed, or no window to ask in. The tool turns
        that into a distinct NOT ANSWERED result rather than an error, so the model does not retry.
        """
        if self._closed or self._stop_event.is_set():
            return None
        if self._dialogs is None or self._win is None:
            return None          # nothing to ask in: report no answer, never invent one
        stopped = lambda stop=self._stop_event: bool(self._closed or stop.is_set())     # polled from another thread
        self._await_user_begin()      # C12: the web path, not the Tk one
        try:
            who, most = self._asking_chat(), self._patience(self._run_chat_id)
            with self._one_question(stopped, most) as mine:
                v = mine and self._dialogs.askquestion(
                    (who + " asks:\n" if who else "") + str(question or ""), list(options or []), _cancel=stopped,
                    timeout=most)
        finally:
            self._await_user_end()
        s = str(v).strip() if v else ""
        return s or None
    def _mcp_elicit(self, server_name: str, params: dict, waiting) -> dict:
        """The page asks, so the window does not wait for the answer."""
        return self._elicit_dialog(server_name, params, waiting)

    def _elicit_dialog(self, server_name: str, params: dict, waiting=lambda: [None]) -> dict:
        """MCP elicitation, asked in the page. `waiting`: see MCPClient._waiting.

        Same subset the Tk form supports: a flat object of string/number/integer/
        boolean, enums shown as the allowed values. Anything deeper is declined rather
        than guessed at - sending a half-understood answer to a server is worse than
        saying nothing.
        """
        # ⚠ The return shape is a contract, not a detail. _mcp_elicit initialises
        # res = {"action": "decline"} and then res.update(<this>), and _handle_elicitation
        # forwards content only when res["action"] == "accept". Returning a bare {field:
        # value} therefore produced {"action": "decline", "field": ...}: the server was told
        # NO after the user had just typed an answer. Every MCP elicitation in the web build
        # silently declined for this reason. The Tk form returns the wrapped shape, which is
        # why it never showed up there - and why reading only one of the two sinks hid it.
        schema = (params or {}).get("requestedSchema") or {}
        props = schema.get("properties") or {}
        if not isinstance(props, dict) or not props:
            return {"action": "decline"}
        lines = []
        for k, v in props.items():
            # Both of these are DECLINES too. They were the two I missed on the first pass by
            # reading only the end of the function - which is the lesson here, not the typo:
            # a contract fix has to cover every exit, and a tail read finds the last one and
            # not the early ones.
            if not isinstance(v, dict):
                return {"action": "decline"}
            kind = str(v.get("type", "string"))
            if kind not in ("string", "number", "integer", "boolean"):
                return {"action": "decline"}
            enum = v.get("enum")
            hint = " [%s]" % ", ".join(str(x) for x in list(enum)[:8]) if enum else ""
            desc = ("\n    " + str(v.get("description"))) if v.get("description") else ""
            lines.append("%s (%s)%s%s" % (k, kind, hint, desc))
        if self._dialogs is None or self._win is None:
            return {"action": "decline"}
        stopped = lambda: bool(self._closed or not waiting())
        for_ = [t or self._turn for t in waiting()]      # of no call: the chat on screen now, also when the user moves on
        chats = [turns.within(t, self._asking_chat, len(for_) > 1) for t in for_]
        for i, t in enumerate(for_):
            turns.within(t, self._await_user_begin, i == 0)      # C12: an elicitation is a question, asked by a server
        try:
            with self._one_question(stopped, self._patience(*(t._run_chat_id for t in for_))) as mine:
                text = mine and self._dialogs.askstring(
                    "MCP server %s is asking%s:" % (server_name, "".join((" or " if i else " for ") + c[0].lower() + c[1:] for i, c in enumerate(chats) if c)),
                    "\n".join(lines) + "\n\nAnswer as: key=value, key=value", _cancel=stopped)
        finally:
            for t in for_:
                turns.within(t, self._await_user_end)
        if not text:
            # Empty input or Cancel. Decline, not accept-with-nothing.
            return {"action": "decline"}
        out: Dict[str, Any] = {}
        for part in str(text).split(","):
            if "=" not in part:
                continue
            k, val = part.split("=", 1)
            k, val = k.strip(), val.strip()
            if k not in props:
                continue
            want = str((props[k] or {}).get("type", "string"))
            try:
                out[k] = (int(val) if want == "integer" else
                          float(val) if want == "number" else
                          val.lower() in ("true", "yes", "1")
                          if want == "boolean" else val)
            except Exception:
                out[k] = val
        if not out:
            # Parsed to nothing (free prose, or only keys the schema did not ask for).
            # Accepting an empty content object would tell the server the user agreed to
            # supply values and supply none; declining is the honest answer.
            return {"action": "decline"}
        return {"action": "accept", "content": out}

    def load_chat(self, cid, force=False, jump_to=None):
        super().load_chat(cid, force=force, jump_to=jump_to)
        if hasattr(self, "_recovery"):
            self._recovery.queue()

    def _render_chips(self) -> None:
        """Attachment chips live in the page's input row (chrome.attachments)."""
        self._chrome_dirty = True
        if hasattr(self, "_recovery"):
            self._recovery.queue()

    def _embed_pil_image(self, img, path: Optional[str] = None,
                         full_uri: Optional[str] = None) -> bool:
        """Embed an image as a data URI the HTML layer emits as <img>.

        The Tk version makes a tk.PhotoImage; this makes the same thumbnail base64, so
        screenshots and generated images still appear inline. False on any failure and
        the caller falls back to a text line, exactly as in Tk.

        full_uri carries the un-downscaled bytes when the caller has them and there is no file to
        re-read (a composer attachment is stored inline). It MUST stay in this signature: the base
        class passes it, and an override that drops a parameter is a TypeError at the call site -
        which the caller's except would swallow into "no image shown", i.e. a silent regression.
        """
        try:
            import base64
            import io as _io
            img.thumbnail((app.THUMB_MAX_DIM, app.THUMB_MAX_DIM))
            if img.mode not in ("RGB", "L", "RGBA"):
                img = img.convert("RGB")
            buf = _io.BytesIO()
            img.save(buf, format="PNG")
            uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(
                "ascii")
            idx = self.chat_text.index("end-1c")
            # path= rides through to the renderer as data-full so a click can fetch the ORIGINAL.
            # Only safe to add here: the Tk build calls real tk.Text.image_create, which rejects an
            # unknown kwarg, and TranscriptBuffer stores **kw into rec.props by design.
            # An inline attachment has no path, so it is addressable by the token the cache hands
            # out instead - same data-full slot, and _image_full_uri knows the difference by prefix.
            token = self._remember_image_full(full_uri) if (full_uri and not path) else ""
            self.chat_text.image_create(idx, image=uri, path=path or token or "")
            self._image_thumbs.append((uri, idx, path))
            self.chat_text.insert("end", "\n")
            self._chrome_dirty = True
            return True
        except Exception:
            return False

    def _on_chat_right_click(self, event) -> Optional[str]:
        return None            # the browser's own context menu covers copy/paste

    def _on_chat_double_click(self, event) -> Optional[str]:
        return None

    def _perm_reflow(self, *_a: Any, **_k: Any) -> None:
        return None

    def _perm_bind_wheel(self, *_a: Any, **_k: Any) -> None:
        return None

    def _perm_tooltip(self, *_a: Any, **_k: Any) -> None:
        return None

    def _add_perm_chip(self, name: str = "", label: str = "", **_k: Any):
        self._chrome_dirty = True
        return WidgetShim("chip", self, name)

    # Skills, MCP servers and the prompt editor are NOT Tk-only: they are panels in the
    # WebView2 settings window already (connection/sampling/conversation/workspace/prompt/
    # skills/mcp/tools/consultant/appearance). Pointing those buttons at Settings is both
    # correct and less code than reimplementing them; my first pass labelled them
    # "unavailable", which would have been a regression against the Tk build.
    def _manage_skills_dialog(self, parent=None) -> None:
        self.open_settings()

    def _add_skill_dialog(self, *a: Any, **k: Any) -> None:
        self.open_settings()

    def _preview_system_prompt(self, *a: Any, **k: Any) -> None:
        self.open_settings()

    def _mcp_servers_dialog(self, *a: Any, **k: Any) -> None:
        self.open_settings()

    def _mcp_add_server_dialog(self, *a: Any, **k: Any) -> None:
        self.open_settings()

    def _draw_mcp_server_rows(self, *a: Any, **k: Any) -> None:
        return None

    def _show_search_results(self, query: str = "", hits: Optional[list] = None) -> None:
        """Full-text hits are published as chrome, not built as Tk rows.

        The Tk version packs a Label per hit into chat_search_hits. The index, the
        grouping and the debouncing all stay in the app (_ensure_search_index,
        _search_group_by_chat, _run_body_search) - only the presentation is replaced,
        which is the whole point of overriding at this boundary rather than rewriting.
        """
        out = []
        # Key names come from the real hit dicts built by search_chats() /
        # _search_chats_scan(): chat_id, title, idx, role, kind, snippet - plus "hits",
        # which _search_group_by_chat adds. My first version guessed chat_title/seq/
        # count and would have rendered blank rows.
        for h in (hits or [])[:40]:
            try:
                out.append({
                    "cid": str(h.get("chat_id", "")),
                    "title": str(h.get("title") or "Untitled"),
                    "snippet": re.sub(r"\s+", " ", str(h.get("snippet") or ""))[:240],
                    "n": int(h.get("hits") or 1),
                    "idx": h.get("idx", ""),
                    "kind": str(h.get("kind") or "live"),
                    "role": str(h.get("role") or ""),
                })
            except Exception:
                continue
        self._search_hits = out
        self._chrome_dirty = True

    def _clear_search_results(self) -> None:
        self._search_hits = []
        self._chrome_dirty = True

    def _autoscroll(self) -> None:
        # The browser owns scrolling and JS decides whether to follow the tail.
        return None

    def _see_input(self, where: str = "insert") -> None:
        return None

    def _set_sidebar_visible(self, visible: bool = True, save: bool = True) -> None:
        """Web equivalent of deskpilot.py:22078.

        Tk unmaps the sidebar pane; here chrome carries one boolean and the page hides the
        <aside>. The important part is that `_sidebar_visible` stays the single source of
        truth - inherited `toggle_sidebar()` reads it, boot restores from settings through it,
        and _chrome_state() publishes it - so all three agree by construction.

        sidebar_width is persisted by set_sidebar_width() (the sash), not here: the web width
        lives in settings continuously, so there is no pre-collapse value to capture."""
        if visible == bool(getattr(self, "_sidebar_visible", True)):
            return                                   # same early-out as the Tk version
        self._sidebar_visible = visible
        self._chrome_dirty = True
        if save:
            self.settings["sidebar_collapsed"] = not visible
            try:
                app.save_settings(self.settings)     # shared key: remembered across both builds
            except Exception:
                pass                                 # a failed save must not eat the toggle

    def _dlg_parent(self):
        # Every Tk dialog is replaced by a page modal, so nothing needs a parent.
        return None

    def _set_window_icon(self) -> None:
        return None

    def apply_dark_titlebar(self) -> None:
        return None

    # ── clipboard: the real thing, not a no-op ────────────────────────────
    def _root_clipboard(self, text: Optional[str] = None):
        if text is None:
            return _win_clipboard_get()
        return _win_clipboard_set(text)

    # ── shutdown ──────────────────────────────────────────────────────────
    def _wait_for_settings(self):
        editor = getattr(self, "_settings_editor", None)
        if not editor:
            return False
        try:
            editor[1].touch()
        except OSError:
            self._set_status("Close Settings before exiting DeskPilot.")
        return True

    def on_close(self) -> None:
        if getattr(self, "_closed", False) or self._wait_for_settings():
            return
        # v1.2.165: stop the pump and wait for it (bounded) BEFORE the saves. It used to keep
        # running UI callbacks on its own thread while on_close serialised the chats on this
        # one - a callback changing a chat mid-save could fail the save. Dialog answers do not
        # go through the pump (Api.dialog_answer), so a shutdown warning still works.
        self._pump_stop.set()
        pump = self._pump
        if pump is not None and pump is not threading.current_thread() and pump.is_alive():
            pump.join(timeout=3.0)
        try:
            super().on_close()
        except Exception:
            traceback.print_exc()
        finally:
            self._pump_stop.set()
            if self._win is not None:
                try:
                    self._win.destroy()
                except Exception:
                    pass


# ── the JS bridge ──────────────────────────────────────────────────────────
def _keep_hours(asked):
    """How long Keep going works. There is always a limit."""
    try:
        hours = min(abs(float(asked)), app.keep.MOST)
    except (TypeError, ValueError):
        hours = 0
    return app.keep.HOURS if not hours > 0 else hours if hours % 1 else int(hours)


def _minimal_times(settings: dict) -> bool:
    """Whether Minimalist mode shows the time stamps."""
    return bool(settings.get("minimal_times", True))


def _reply_at(settings: dict) -> Optional[list]:
    """Where the user put the "Reply ready" message: [left, top]. None for its own place."""
    try:
        x, y = settings.get("reply_alert_at")
        return [max(0, min(20000, int(v))) for v in (x, y)]
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_int(val: Any, default: int) -> int:
    """Settings are hand-editable JSON: a string, None or float must not raise in chrome."""
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


FONT_PX_MIN, FONT_PX_MAX = 8, 24     # union of the schema's ui (8-20) and chat (8-24) bounds


def _font_int(settings, key: str, fallback: int) -> int:
    """One font size from settings, always an int.

    `settings.get(key, fallback)` does NOT protect you here: when the key EXISTS with a null value
    it returns None, and int(None) raises. The Tk store on this machine literally holds
    "chat_font_size": null, so the old inline int() would have thrown inside _chrome_state - which
    runs on every 20 Hz push - the moment the web build read a store written by a version that left
    the key null. A bad font value should fall back to the default, never take the window down.

    Two rules, deliberately different:
      * not a number at all -> the documented default, because there is nothing to salvage;
      * a number out of range -> the nearest legal size, because the intent is readable.
    The range is the union of the two schema bounds (ui 8-20, chat 8-24) rather than a per-key
    copy of them: this is a DISPLAY floor and ceiling, and settings validation already happens on
    save in settings_schema. Duplicating per-key limits here would give one setting two sources of
    truth that can disagree.
    """
    try:
        v = int(settings.get(key))
    except (TypeError, ValueError):
        return int(fallback)
    return max(FONT_PX_MIN, min(FONT_PX_MAX, v))


PANEL_W_MIN, PANEL_W_MAX = 260, 900
PANEL_TABS = ("files", "plan", "agents", "shell", "context")       # "shell" is the Activity tab
PANEL_TABS_OLD = {"diff": "files", "live": "shell"}                 # merged in v1.2.149


def _clamp_compact_pct(v: Any) -> int:
    """The auto-compaction threshold as a 0-100 percent, or 0 when compaction is off.

    Same shape as _clamp_panel_w(): the bridge is a trust boundary, so a malformed setting becomes a
    number the page can divide by rather than NaN. 0 means "never", which the Context tab renders as
    no "Compacts in" row at all rather than a misleading zero.
    """
    try:
        n = int(float(v))
    except (TypeError, ValueError, OverflowError):
        return 0
    return n if 0 < n <= 100 else 0


def _clamp_panel_w(v: Any) -> int:
    """Panel width from settings, always inside the range the sash can produce."""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 380
    return max(PANEL_W_MIN, min(PANEL_W_MAX, n))


def _persist_setting(w, key: str, value: Any) -> bool:
    """Write one settings key through the REAL save path, skipping an unchanged write.

    Same shape as set_sidebar_width / set_composer_height: compare first so a no-op drag never
    touches the store. A failed save does not eat the interaction, but the user is told.
    """
    if w.settings.get(key) == value:
        return False
    w.settings[key] = value
    try:
        saved = app.save_settings(w.settings)
    except Exception:
        saved = False
    if saved is False:
        w._set_status("\u26a0 This change could not be saved. It lasts until you close DeskPilot.")
    return True


def _clamp_panel_tab(v: Any) -> str:
    """Tab name from settings. An unknown value falls back to Files rather than blanking the tab
    bar - the page renders tabs from this string, so a stale value must not be able to hide them."""
    s = str(v or "").strip().lower()
    s = PANEL_TABS_OLD.get(s, s)
    return s if s in PANEL_TABS else "files"
# v1.2.161: largest file the composer accepts by drag-and-drop or paste. The bytes cross the
# JS bridge as base64, so this is about the bridge, not the model; the paperclip has no limit.
ATTACH_DATA_MAX = 25 * 1024 * 1024


# v1.2.164: the most toasts held while the window cannot be reached; the oldest go first.
DICTATED_TRIES = 20        # a phrase waits this many quarter seconds for a page that is loading
TOAST_QUEUE_MAX = 50


class Api:
    """Methods the page calls.

    Contract (the same one test_backend_facade.py enforces for the settings bridge):
    return only JSON-serialisable values, and never touch app state on the calling
    thread - pywebview invokes these on its own worker thread.
    """


    def delete_chats(self, ids: list) -> dict:
        """Delete several chats; the page already asked for one confirmation."""
        wanted = [str(i) for i in (ids or [])]

        def go():
            failed, batch = [], []
            for cid in wanted:
                if cid not in self.w.chats["chats"]:
                    continue
                try:
                    # v1.2.161: by id, no load_chat() per chat, no dialog (the page offered
                    # Undo). v1.2.163: removed in memory only - ONE save for the whole batch.
                    self.w.delete_chat(False, cid=cid, load_next=False, batch=batch)
                except Exception as e:                       # noqa: BLE001
                    title = (self.w.chats["chats"].get(cid) or {}).get("title") or cid
                    failed.append("%s (%s)" % (title, e))
            if batch:
                if not self.w.chats["order"]:
                    # v1.2.164: every chat went. new_chat() saves the whole store itself (the
                    # deletions included), so that save is the only one - not one more.
                    self.w.new_chat()
                else:
                    app.save_chats(self.w.chats)
                try:
                    keep = app._referenced_image_keys(self.w.chats)
                except Exception:
                    keep = set()
                for cid, chat in batch:          # files only AFTER the save, as before
                    try:
                        self.w._reclaim_chat_files(cid, chat, keep)
                    except Exception:
                        pass
                self.w._refresh_chat_list()
            # Whatever was on screen may be gone now: show the first chat left.
            cur = self.w.current_chat_id
            if (not cur or cur not in self.w.chats["chats"]) and self.w.chats["order"]:
                self.w.load_chat(self.w.chats["order"][0], force=True)
            if failed:
                # These used to vanish into a bare `except: pass`, so a chat that would not
                # delete just stayed in the list with no word why.
                self.w._push_event("toast", {"level": "error", "message":
                    "Could not delete %d chat(s): %s" % (len(failed), "; ".join(failed)[:300])})

        r = self._call(go, timeout=320.0)
        return self._state_or(r)

    def move_chats(self, ids: list, delta: int = 1) -> dict:
        """Move the selected chats as one block up (-1) or down (+1)."""
        ids_set = {str(i) for i in (ids or [])}

        def go():
            order = self.w.chats["order"]
            idxs = [i for i, c in enumerate(order) if c in ids_set]
            if not idxs:
                return
            block = [order[i] for i in idxs]
            rest = [c for c in order if c not in ids_set]
            pos = max(0, min(len(rest), idxs[0] + int(delta)))
            order[:] = rest[:pos] + block + rest[pos:]
            app.save_chats(self.w.chats)
            self.w._refresh_chat_list()

        r = self._call(go)
        return self._state_or(r)

    def place_group(self, name: str, neighbour: str, after: bool = False) -> dict:
        """The end of a drag: this project's group now stands directly before or after that one. The chats keep their places."""
        def go():
            order = self.w._group_order()
            if name == neighbour or name not in order or neighbour not in order:
                return
            order.remove(name)
            order.insert(order.index(neighbour) + bool(after), name)
            own = self.w.settings.get("chat_group_order")
            before = ""
            for p in own if isinstance(own, list) else []:       # one without chats now keeps its place, for when it has some again
                if isinstance(p, str) and p not in order:
                    order.insert(order.index(before) + 1 if before else 0, p)
                before = p if p in order else before
            _persist_setting(self.w, "chat_group_order", order)
            self.w._chrome_dirty = True
        return self._state_or(self._call(go))

    def place_chat(self, cid: str, neighbour: str, after: bool = False) -> dict:
        """The end of a drag: this chat now stands directly before or after that one. Only the moved chat changes its place, so
        it does not matter what else the list shows or hides, and nothing can get lost or appear twice."""
        def go():
            order = self.w.chats["order"]
            if cid == neighbour or cid not in order or neighbour not in order:
                return
            new = [c for c in order if c != cid]
            new.insert(new.index(neighbour) + bool(after), cid)
            if new != order:
                order[:] = new
                app.save_chats(self.w.chats)
                self.w._refresh_chat_list()
                self.w._set_status("\U0001F4AC Chat order updated")   # same note as the Tk build

        return self._state_or(self._call(go))

    def writing_now(self, cid: str) -> dict:
        return {"text": self.w.writing_now(cid)}

    def __init__(self, w: WebApp):
        self.w = w
        self._plan_probe = cache_probe.Probe(w)
        if hasattr(w, "_flows"):
            w._flows.call = self._call

    def _call(self, fn, *a, timeout: float = 300.0, cancel_queued=False) -> Any:
        """Run fn on the UI thread and wait for its result.

        Blocking is correct here only because the caller is pywebview's bridge thread.
        A modal dialog blocks the pump and therefore blocks this wait, which is why the
        default timeout matches the dialog timeout rather than being shorter.
        """
        if threading.current_thread() is self.w._pump:
            return fn(*a)
        box: Dict[str, Any] = {}
        ev = threading.Event()
        if cancel_queued:
            from concurrent.futures import Future
            claim = Future()

        def run():
            if cancel_queued and not claim.set_running_or_notify_cancel():
                return
            try:
                box["v"] = fn(*a)
            except Exception as e:
                box["e"] = "%s: %s" % (type(e).__name__, e)
                box["tb"] = traceback.format_exc()[-1200:]
            finally:
                ev.set()

        self.w._ui_queue.put(run)
        if not ev.wait(timeout=timeout):
            if not cancel_queued:
                return {"ok": False, "error": "UI thread did not answer in %ss" % timeout}
            if claim.cancel():
                return {"sent": False, "error": "Send timed out before delivery. Draft kept."}
            # The pump already owns this send (possibly in a confirmation dialog).
            # Only its actual result can release the composer's duplicate-send guard.
            ev.wait()
        if "e" in box:
            return {"ok": False, "error": box["e"], "trace": box.get("tb", "")}
        return box.get("v")

    @staticmethod
    def _is_error(v: Any) -> bool:
        """True when v is _call()'s failure payload rather than real data.

        _call() returns {"ok": False, "error": ..., "trace": ...} on failure, and
        that IS a dict - so a bare isinstance(v, dict) test passes it through as if it
        were chrome state (v1.2.123: NEW-2). Checking the key is the only honest test.
        """
        return isinstance(v, dict) and v.get("ok") is False and "error" in v

    def _state(self) -> dict:
        v = self._call(self.w._chrome_state)
        if self._is_error(v):
            # Do not hand a chats-less error dict to the page: its `if (r && r.chats)`
            # guard would silently skip the repaint and the user would see a frozen UI
            # with no message. The `error` key is what web_ui.html's call() toasts.
            return {"chats": [], "current": None,
                    "error": v.get("error") or "UI thread error"}
        return v if isinstance(v, dict) else {"chats": [], "error": str(v)}

    def _ok_or(self, r) -> dict:
        """v1.2.165: {"ok": bool} for a call that returns a flag - but an ERROR dict passes
        through. bool() of {"ok": False, "error": ...} is True, so failures read as success."""
        return r if self._is_error(r) else {"ok": bool(r)}

    def _state_or(self, r):
        """Return the error payload if the mutation failed, else fresh state.

        This is the ONE line the 26 mutators were missing (v1.2.123: NEW-1). Without
        it a failed delete/rename/permission-change discarded the error and returned
        valid-looking state, so the page repainted exactly as if it had worked and the
        toast never fired. Api.send already did this by hand; this is the same test.
        """
        return r if self._is_error(r) else self._state()

    # ── reads ─────────────────────────────────────────────────────────────
    def boot(self) -> dict:
        def snap():
            return {"chrome": self.w._chrome_state(),
                    "recovery": self.w._recovery.boot() if hasattr(self.w, "_recovery") else {},
                    "notes": [*getattr(app._active_store(), "notes", ()), *app.START_NOTES],
                    "appearance": self.w.settings.get("desktop_appearance", {}),
                    "css": self.w._html.stylesheet(),
                    "html": self.w._html.render(self.w.chat_text)}
        r = self._call(snap)
        if isinstance(r, dict) and r.get("error"):
            return r
        r = dict(r or {})
        r["pending_toasts"] = self.w._take_toasts()
        return r

    def state(self) -> dict:
        return self._state()

    def save_session(self, client: str, seq: int, drafts: dict) -> dict:
        return self.w._recovery.update(client, seq, drafts)

    def dismiss_session(self, ident: str) -> dict:
        return self.w._recovery.dismiss(ident)

    def branch_history(self, cid: str) -> dict:
        import recovery
        def view():
            if not cid or cid != self.w.current_chat_id:
                return {"error": "Select a conversation first."}
            return recovery.history(self.w.current_chat())
        return self._call(view)

    def branch_chat(self, data: dict) -> dict:
        import recovery
        result = self._call(recovery.branch, self.w, data)
        if result.get("error"):
            return {"error": result["error"]}
        return dict(self._state(), branch_result=result)

    def open_development(self, profile: dict, rel: str = "", game: bool = False) -> dict:
        import development
        try:
            return development.launch(self, profile, rel, UI_HTML.with_name("development.html"), game,
                                      _font_int(self.w.settings, "ui_font_size", 12))
        except Exception as exc:
            return {"error": str(exc)}

    def plan_cache_test(self, action: str) -> dict:
        # Never accept user-supplied URLs, prompts or model options from the page.
        return self._plan_probe.handle(action)

    def usage_dashboard(self, opts: dict) -> dict:
        try:
            def labels():
                rows=self.w.chats.get("chats",{})
                cid=self.w.current_chat_id
                return ({k:str(r.get("title") or "New chat")[:100] for k,r in rows.items()},cid,
                        dict(rows.get(cid) or {}))
            titles,cid,chat=self._call(labels)
            return app.usage_meter.report(app.DATA_DIR,opts or {},titles,cid,chat)
        except Exception as exc:
            return {"error":"Could not read usage ("+type(exc).__name__+")."}

    def memory_manager(self, action: str, data: dict) -> dict:
        import memory_hub
        try:
            args=dict(data or {})
            if action=="export":
                args["path"]=app.filedialog.asksaveasfilename(initialfile="DeskPilot-memory.zip",
                                                              filetypes=[("ZIP archive","*.zip")])
            if action=="import":
                if not args.get("token"):
                    self._memory_archive=app.filedialog.askopenfilename(filetypes=[("ZIP archive","*.zip")])
                args["path"]=getattr(self,"_memory_archive","")
            with memory_hub.LOCK:
                store=memory_hub.Store(dict(self.w.settings))
                if action!="status" and args.get("root")!=str(store.ws):
                    raise ValueError("File Workspace changed. Reopen Memory.")
                return store.dispatch(action,args)
        except Exception as exc:
            return {"error":str(exc)[:500]}

    def projects(self, action: str, data: dict) -> dict:
        import project_hub
        try:
            if action.startswith("snapshot_"):
                import recovery
                return recovery.snapshots(self.w, action, data)
            return project_hub.dispatch(self, action, data)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}

    def inspector_state(self) -> dict:
        return self._call(lambda: {"chrome": self.w._chrome_state(),
                                   "appearance": self.w.settings.get("desktop_appearance", {})})

    def save_appearance(self, values: dict) -> dict:
        def go():
            if not isinstance(values, dict) or len(json.dumps(values)) > 131072:
                return {"ok": False, "error": "Appearance settings too large."}
            updated = dict(self.w.settings, desktop_appearance=values)
            if not app.save_settings(updated):
                return {"ok": False, "error": "Could not save appearance settings."}
            self.w.settings["desktop_appearance"] = values
            return {"ok": True}
        return self._call(go)

    def desktop_info(self, action: str) -> dict:
        return runtime.info(action, app.VERSION, app._active_store())

    def workspace(self, action: str, data: dict) -> dict:
        import workspace
        try:
            if action == "health":
                return workspace.health(self)
            if action == "resources":
                return workspace.resources()
            result = self._call(workspace.profiles, self.w, action, data, _clamp_panel_tab, _clamp_panel_w)
            if action in ("apply", "position") and not self._is_error(result):
                result.update(self._state())
            return result
        except Exception as exc:
            return {"error": str(exc)[:240]}

    def productivity(self, action: str, data: dict) -> dict:
        import productivity
        try:
            return productivity.handle(self, action, data)
        except Exception as exc:
            return {"error": str(exc)[:500]}

    def workflows(self, action: str, data: dict) -> dict:
        if action == "probe":
            import workflows, workflow_ai
            catalog = self._call(lambda: workflows.models(self.w))
            if self._is_error(catalog):
                return catalog
            try:
                checked = workflow_ai.probe(catalog)
            except Exception as exc:
                return {"error": str(exc)[:200]}
            def finish():
                if data.get("cid") != self.w.current_chat_id:
                    raise ValueError("Chat changed. Reopen Workflows.")
                self.w._flows.access.health.update(checked)
                return self.w._flows.dispatch("get", data)
            return self._call(finish)
        if action == "start" and any(s.get("role") == "Test" for s in data.get("steps", [])):
            import workflow_ai
            info=self._call(lambda: self.w._flows.dispatch("get",data))
            if self._is_error(info):
                return info
            labels=[data.get("test","") if s["role"]=="Test" else
                    info["models"].get(s.get("model"),"Missing model") for s in data["steps"]]
            if not workflow_ai.confirm(self.w,data,labels,manual=True):
                return {"cancelled":True}
        return self._call(lambda: self.w._flows.dispatch(action, data))

    def lab(self, action: str, data: dict) -> dict:
        try:
            cid = self._call(lambda: self.w.current_chat_id)
            if data.get("cid", cid) != cid:
                return {"error": "Chat changed. Reopen Model Lab."}
            if action == "run":
                return self.w._lab.dispatch(action, data, cid)
            return self._call(lambda: self.w._lab.dispatch(action, data, cid))
        except Exception as exc:
            return {"error": str(exc)}

    def model_menu(self) -> dict:
        def go():
            s = self.w.settings
            import model_lab
            starred = lambda c: self.w._lab.data["configs"].get(model_lab.identity(c), {}).get("favorite", False)
            return {"stars": [n for n in getattr(self.w, "_listed_models", []) if starred(dict(self.w._conn_on_screen(), model_name=n))],
                    "profiles": [{"name": p["name"], "model": p["model_name"], "star": starred(app.profile_apply(s,p["name"]))}
                                 for p in app._profiles(s)],
                    "models": getattr(self.w, "_listed_models", []),
                    "default": connection.of_chat(s.stored(), None).get("model_name") or "",
                    "server": s.get("server_url", "")}
        return self._call(go)

    def choose_model(self, kind: str, value: str, server: str) -> dict:
        def go():
            w = self.w
            if w.settings.get("server_url", "") != server:
                return {"ok": False, "error": "Another chat was opened. Reopen the model menu."}
            r = w.choose_model(kind, value)
            return r if r.get("error") else None
        return self._state_or(self._call(go))

    def default_model(self) -> dict:
        def go():
            r = self.w.default_model()
            return r if r.get("error") else None
        return self._state_or(self._call(go))

    def permission_level(self, section: str, name: str, level: str, cid: str) -> dict:
        def go():
            w = self.w
            rows = w._permission_sections().get(section, [])
            if (not rows or level not in app.PERM_CYCLE or (w._tools_off_snapshot() and not name)
                    or (w.current_chat_id or "") != cid):
                return {"ok": False, "error": "Tool availability changed. Reopen the group."}
            targets = [r for r in rows if not name or r["name"] == name]
            if not targets or any(r["mode"] for r in targets):
                return {"ok": False, "error": "This permission is controlled by the current mode."}
            tp = dict(w.settings.get("tool_permissions") or {})
            for r in targets:
                tp[r["name"]] = level
            updated = dict(w.settings, tool_permissions=tp)
            single = w._tools_off_snapshot() and level != "off"
            if single:
                updated.pop("tools_off_snapshot", None)
            if not app.save_settings(updated):
                return {"ok": False, "error": "Could not save permissions."}
            if single:
                w.settings.pop("tools_off_snapshot", None)
                w._set_status("Enabled only " + name + ". Other tools remain off.")
            w.settings["tool_permissions"] = tp
            w._chrome_dirty = True
        return self._state_or(self._call(go))

    def code_file(self, action: str, suggested: str, source: str) -> dict:
        """The native picker owns the path for both actions."""
        import difflib
        if action == "save":
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(suggested))[:120]
            path = app.filedialog.asksaveasfilename(initialfile=safe, filetypes=[("All files", "*.*")])
        elif action == "compare":
            path = app.filedialog.askopenfilename(filetypes=[("All files", "*.*")])
        else:
            return {"ok": False, "error": "Unknown file action"}
        if not path:
            return {"cancelled": True}
        p = Path(path)
        try:
            if action == "save":
                p.write_text(source, encoding="utf-8", newline="")
                return {"saved": p.name}
            if p.stat().st_size > 2000000 or len(source) > 2000000:
                return {"ok": False, "error": "Compare supports text files up to 2 MB."}
            old = p.read_text(encoding="utf-8-sig")
            diff = difflib.unified_diff(old.splitlines(), source.splitlines(),
                                        fromfile=p.name, tofile="Chat version", lineterm="")
            return {"diff": "\n".join(diff), "name": p.name}
        except (OSError, UnicodeError) as e:
            return {"ok": False, "error": str(e)}

    def detach_inspector(self, tab: str) -> dict:
        tab = _clamp_panel_tab(tab)
        if tab not in ("files", "plan", "agents", "shell", "context"):
            return {"ok": False, "error": "Unknown inspector tab."}
        pops = self.__dict__.setdefault("_popouts", {})
        key = "inspector:" + tab
        if key in pops:
            pops[key].restore()
            pops[key].show()
            return {"ok": True}
        html = UI_HTML.read_text(encoding="utf-8").replace("<body>", '<body data-detached="' + tab + '">', 1)
        import window_layout
        win = window_layout.create(webview.create_window, "inspector:"+tab, 520,720,
                                   title="DeskPilot - Inspector",html=html,js_api=self,
                                   min_size=(350,300),text_select=True)
        pops[key] = win
        def gone(*_):
            pops.pop(key, None)
        win.events.closed += gone
        return {"ok": True}

    def focus_fullscreen(self) -> dict:
        try:
            self.w._win.toggle_fullscreen()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ── actions ───────────────────────────────────────────────────────────
    def send(self, text: str, replace_index=None, attachments=None, chat_id=None) -> dict:
        def go():
            if chat_id is not None and chat_id != (self.w.current_chat_id or ""):
                return {"sent": False, "error": "Chat changed before sending. Draft kept."}
            self.w.input_text.delete("1.0", "end")
            if text:
                self.w.input_text.insert("1.0", text)
            idx = replace_index if isinstance(replace_index, int) else None
            self.w._replace_index = idx
            staged = self.w._attachments
            accepted = False
            try:
                # Reused images are a temporary overlay. On refusal the browser still
                # owns the edit and its chips, and the picked files stay untouched.
                if idx is not None and attachments:
                    old = [Path(str(p)) for p in attachments if str(p).strip()]
                    self.w._attachments = list(dict.fromkeys(old + list(staged)))
                accepted = self.w.send_message() is True
                return {"sent": accepted}
            finally:
                self.w._replace_index = None
                if not accepted:
                    self.w._attachments = staged
                self.w._chrome_dirty = True
        # Chrome is already dirty. A second synchronous state request would put
        # the acknowledgement behind a potentially expensive transcript paint.
        result = self._call(go, timeout=30.0, cancel_queued=True)
        if chat_id is None and isinstance(result, dict) and "sent" in result and not result.get("error"):
            # Legacy callers without a chat identity expect the full chrome response.
            return {**self._state(), **result}
        return result

    def edit_last_message(self) -> dict:
        """C10: what the last user message says, and what resending would discard.

        Read-only by design (see deskpilot.edit_last_message). Returns ok=False plus a `note`
        explaining why when editing is unavailable, so the shell can say so instead of opening an
        editor that would fail.
        """
        r = self._call(self.w.edit_last_message)
        if isinstance(r, dict) and r.get("error"):
            return r
        return r if isinstance(r, dict) else {"ok": False, "note": str(r)}

    def stop_all(self, cid: str) -> dict:
        return self.w._stop_all_chat(str(cid or ""))

    def stop(self) -> dict:
        # Signal from the bridge thread even if the UI pump is inside a modal.
        w = self.w
        token = w._stop_event
        if not w._busy:
            return {"stopping": False}
        token.set()
        def show():
            if w._busy and w._stop_event is token:
                w.stop_generation()
        w._ui_queue.put(show)
        return {"stopping": True}

    def new_chat(self) -> dict:
        r = self._call(self.w.new_chat)
        return self._state_or(r)

    def select_chat(self, cid: str) -> dict:
        r = self._call(self.w.load_chat, str(cid))
        return self._state_or(r)

    def delete_chat(self, cid: str) -> dict:
        # delete_chat() acts on the CURRENT selection, so select first. Getting this
        # wrong would delete the wrong conversation, which is why it is explicit here.
        # v1.2.122: load_chat() did NOT used to update that selection, so this pair
        # silently resolved to whichever chat was active BEFORE the click - the
        # explicitness here was decorative. load_chat() now repairs the mirror on both
        # its paths (see _sync_list_selection); do not remove that to "simplify".
        # v1.2.161: by id, so nothing is loaded just to be deleted, and with no Python-side
        # yes/no: the page used to ask with confirm() AND then this asked again. The page now
        # holds the delete back for a few seconds with an Undo instead of asking at all.
        def go():
            self.w.delete_chat(False, cid=str(cid))
        r = self._call(go, timeout=320.0)
        return self._state_or(r)

    def export_chat(self, cid: str) -> dict:
        """v1.2.161: save one chat as Markdown (the Tk build's File > Export, by id)."""
        r = self._call(lambda: self.w.export_chat(str(cid)), timeout=320.0)
        return self._state_or(r)

    def rename_chat(self, cid: str) -> dict:
        def go():
            self.w.load_chat(str(cid))
            self.w.rename_chat()
        r = self._call(go, timeout=320.0)
        return self._state_or(r)

    def set_thinking(self, level: str) -> dict:
        # Set the shim's value, then call the APP's handler. The handler owns the rules
        # (chat field vs _pending_thinking for a welcome-state chat, save, combo sync),
        # so re-deriving them here would be a second implementation free to drift.
        def go():
            if level not in self.w._THINK_CHOICES:
                return
            value = "Off" if level == "none" else next(v for v in app.THINK_VALUES if v.lower() == level)
            self.w.think_combo.set(value)
            self.w._on_thinking_selected()
            self.w.settings["new_chat_thinking"] = self.w.think_combo.get()
            if not app.save_settings(self.w.settings):
                self.w._set_status("Could not save new chat defaults to disk.")
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def set_temperature(self, value: str) -> dict:
        if value not in ("", None):
            try:
                _tv = float(value)
            except (TypeError, ValueError):
                return {"ok": False, "error": "Temperature must be a number."}
            if _tv != _tv or _tv in (float("inf"), float("-inf")):
                return {"ok": False, "error": "Temperature must be a finite number."}

        def go():
            self.w.temp_combo.set("" if value in ("", None) else str(float(value)))
            self.w._on_temp_selected()
            self.w.settings["new_chat_temperature"] = self.w.temp_combo.get()
            if not app.save_settings(self.w.settings):
                self.w._set_status("Could not save new chat defaults to disk.")
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def set_studio_mode(self, mode: str) -> dict:
        if mode not in app.STUDIO_MODES:
            return {"ok": False, "error": "Unknown Studio mode"}
        def go():
            self.w._apply_studio_mode(mode)
            self.w._chrome_dirty = True
        self._call(go)
        return {"ok": True}

    def cycle_studio(self) -> dict:
        def go():
            self.w._apply_studio_mode(app.studio_next_mode(self.w._studio_mode()))
            self.w._chrome_dirty = True
        self._call(go)
        return {"ok": True}

    def set_sidebar_width(self, px: Any) -> dict:
        """Persist the sidebar width after a sash drag (settings key shared with the Tk build).

        Clamped here as well as in the page: the bridge is a trust boundary, and a bad value
        would otherwise be written to the store and read back by the desktop app."""
        try:
            w = int(px)
        except (TypeError, ValueError):
            return {"ok": False}
        # 170 = Tk's pane minsize. The ceiling must stay ABOVE what the Tk build writes:
        # it saves winfo_width() uncapped and the live profile already holds 800, so a
        # tighter web clamp silently shrank the user's pane on the first drag.
        w = max(170, min(900, w))

        def go():
            if _safe_int(self.w.settings.get("sidebar_width"), 246) == w:
                return False                   # unchanged: do not touch disk
            self.w.settings["sidebar_width"] = w
            # Keep the shim honest. DeskpilotApp.on_close() and _set_sidebar_visible() persist
            # int(self.sidebar.winfo_width()), so without this line a later close writes whatever
            # width the shim last saw - not the one the user dragged to - over the value saved
            # here. Same object, one source of truth.
            try:
                self.w.sidebar.configure(width=w)
            except Exception:
                pass
            try:
                app.save_settings(self.w.settings)
            except Exception:
                pass                           # a failed save must not eat the resize
            return True

        return self._ok_or(self._call(go))

    def set_reply_alert(self, x: Any, y: Any) -> dict:
        """Keep the place that the "Reply ready" message was dragged to. The page fits it into the window."""
        place = _reply_at({"reply_alert_at": [x, y]})
        if not place:
            return {"ok": False}

        def go():
            self.w.settings["reply_alert_at"] = place
            try:
                app.save_settings(self.w.settings)
            except Exception:
                pass                           # it still stands there until the next start
            return True

        return self._ok_or(self._call(go))

    def set_composer_height(self, px: Any) -> dict:
        """Persist the height the user dragged the composer's grip to.

        Same shape as set_sidebar_width(): clamp in Python because the bridge is a trust boundary,
        skip the write when nothing changed, and never let a failed save eat the resize.

        0 means "no fixed height - autosize to content", which is what the grip's double-click
        resets to. The value is deliberately NOT applied by autosize(); the page only honours it
        until the user types, at which point autosize legitimately takes over again (see the
        composer comment in web_ui.html).
        """
        try:
            h = int(px)
        except (TypeError, ValueError):
            return {"ok": False}
        if h != 0:
            h = max(32, min(600, h))     # 32 ~= the CSS min-height floor; 600 keeps it sane

        def go():
            if _safe_int(self.w.settings.get("composer_height"), 0) == h:
                return False
            self.w.settings["composer_height"] = h
            try:
                app.save_settings(self.w.settings)
            except Exception:
                pass
            return True

        return self._ok_or(self._call(go))

    # ── right-hand inspector panel (SOW batch 3) ─────────────────────────────
    # Every setter here saves IMMEDIATELY. SOW 7a is explicit about why: the sidebar width was
    # lost for a night because the value was derived from a widget in on_close() and a shim
    # answered with a hardcoded 800. The panel has no close-time write at all.
    def set_panel_open(self, on: Any) -> dict:
        """Open or close the inspector. Persisted the moment the user clicks."""
        def go():
            return _persist_setting(self.w, "panel_open", bool(on))
        return self._ok_or(self._call(go))

    def set_panel_width(self, px: Any) -> dict:
        """Persist the width the user dragged the panel's sash to.

        Clamped in Python because the bridge is a trust boundary - the page can send anything.
        """
        try:
            w = int(px)
        except (TypeError, ValueError):
            return {"ok": False}
        w = max(PANEL_W_MIN, min(PANEL_W_MAX, w))

        def go():
            return _persist_setting(self.w, "panel_width", w)
        return self._ok_or(self._call(go))

    def set_panel_tab(self, tab: Any) -> dict:
        """Remember the last-used tab, so reopening the panel returns to it."""
        t = _clamp_panel_tab(tab)

        def go():
            return _persist_setting(self.w, "panel_tab", t)
        return self._ok_or(self._call(go))

    def toggle_plan(self) -> dict:
        """Flip plan mode for this conversation.

        No second _chrome_state() and no returned payload beyond ok: the pump pushes
        the new chrome within one 50 ms tick, and computing it twice per click is what
        made the Studio toggle feel laggy (v1.2.x).
        """
        def go():
            self.w._apply_plan_mode(not app.chat_plan(self.w._plan_chat_view()))
        self._call(go)
        return {"ok": True}

    def panel_plan(self) -> dict:
        """The plan text, on demand. Bounded by PLAN_DOC_MAX on the way in, so this
        cannot be talked into shipping an unbounded string across the bridge.
        """
        def go():
            chat = self.w.current_chat()
            return {"doc": app.plan_doc_of(chat)[:app.PLAN_DOC_MAX],
                    "steps": app.plan_steps_of(app.plan_doc_of(chat)),
                    "todos": app.todos_of(chat)}
        r = self._call(go)
        return r if isinstance(r, dict) and not self._is_error(r) else {"error": str(r)}

    def command_monitor(self, changes=None):
        def go():
            if changes is not None:
                cfg=app.dialogs.options({"dialog_watch":changes})
                if cfg!=changes or not app.dialogs.supported():
                    return {"error":"Invalid dialog preferences."}
                if not app.save_settings(dict(self.w.settings,dialog_watch=cfg)):
                    return {"error":"Could not save dialog preferences."}
                self.w.settings["dialog_watch"]=cfg
                self.w._chrome_dirty=True
            return app.dialogs.state(self.w,self.w.current_chat_id or "")
        return self._call(go)

    def dialog_diagnostic(self):
        return app.dialogs.diagnostic()

    def dialog_preview(self):
        return app.dialogs.preview(self.w,self.w.current_chat_id or "")

    def tool_activity_detail(self, chat_id: str, call_id: str,
                             call_ref: str, output_ref: str) -> dict:
        """Fetch drawer text on demand, bound to this conversation and render."""
        def read():
            unavailable = {"ok": False, "error": "This entry has changed. Reopen it in the conversation."}
            if not chat_id or chat_id != self.w.current_chat_id or not (call_ref or output_ref):
                return unavailable
            result = {"ok": True, "call": "", "output": ""}
            name = None
            for kind, ref in (("call", call_ref), ("output", output_ref)):
                if not ref:
                    continue
                if not isinstance(ref, str):
                    return unavailable
                entry = self.w._accordions.get(ref) or {}
                meta = entry.get("activity") or {}
                if (meta.get("kind") != kind or meta.get("tool-id") != call_id or
                        (name is not None and meta.get("tool") != name)):
                    return unavailable
                name = meta["tool"]
                value = entry.get("payload")
                if value is not None:
                    result[kind] = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
            return result
        return self._call(read)

    def activity_earlier(self, chat_id: str, before: int) -> dict:
        """Page backwards through stored calls without enlarging every UI update."""
        def read():
            if not chat_id or chat_id != self.w.current_chat_id or type(before) is not int:
                return {"ok": False}
            chat = self.w.chats["chats"].get(chat_id) or {}
            messages = chat.get("messages") or []
            if not 0 < before < len(messages):
                return {"ok": False}
            return {"ok": True, "rows": self.w._panel_shell({"messages": messages[:before]})}
        return self._call(read)

    def activity_full_output(self, chat_id: str, idx: int) -> dict:
        def read():
            if not chat_id or chat_id != self.w.current_chat_id:
                return {"ok": False}
            detail = self.w._panel_shell_output(chat_id, idx)
            if detail.get("ok") and detail.get("truncated"):
                raw = self.w.chats["chats"][chat_id]["messages"][int(idx)]["content"]
                detail.update(truncated=False, output=raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))
            return detail
        return self._call(read)

    def panel_shell_output(self, idx: int) -> dict:
        """The full result of one logged command. Fetched on click, never per push."""
        r = self._call(lambda: self.w._panel_shell_output(self.w.current_chat_id or "",
                                                          idx))
        return r if isinstance(r, dict) else {"ok": False, "name": "", "args": "",
                                              "state": "error", "output": "",
                                              "note": "the app did not answer"}

    def panel_bg_output(self, jid: str) -> dict:
        """One live background command's captured output. Fetched on click, never per push.

        The tail is capped by BG_OUTPUT_CAP in the job itself, so this cannot put an unbounded
        string on a 20 Hz repaint no matter what the command prints.
        """
        r = self._call(lambda: self.w._panel_bg_output(jid))
        return r if isinstance(r, dict) else {"ok": False, "command": "", "state": "error",
                                              "output": "",
                                              "note": "the app did not answer"}

    def panel_live_output(self, rid: str, since: int = 0) -> dict:
        """One running command's output, from byte `since` on. Fetched while the tab is visible.

        A DELTA, not a resend: the page passes back the `next` offset it received, so a 400 KB
        command costs 400 KB in total rather than 400 KB per poll. Containment (which chat the row
        belongs to) is enforced in the backend, not here, because the id is guessable.
        """
        r = self._call(lambda: self.w._panel_live_output(rid, since))
        return r if isinstance(r, dict) else {"ok": False, "output": "", "next": 0,
                                              "state": "gone",
                                              "note": "the app did not answer"}

    def panel_live_background(self, rid: str) -> dict:
        """Ask the command owner to transfer this one live lead shell."""
        r = self._call(lambda: self.w._request_move(rid))
        return r if isinstance(r, dict) else {"ok": False, "error": "The app did not answer."}

    def panel_live_clear(self) -> dict:
        """Drop the finished Live rows for this chat. Running ones stay - clearing a live command
        would make the tab claim nothing is happening while a process is still producing output."""
        n = self._call(lambda: self.w._live_clear())
        if self._is_error(n):                     # v1.2.165: int() of an error dict raised
            return n
        return {"ok": True, "cleared": int(n or 0)}

    def panel_bg_kill(self, jid: str) -> dict:
        """Stop one live background command from the Shell tab.

        Ownership is checked HERE, not trusted from the page: _bg_kill has no chat filter of
        its own (the tool path adds one), so a stale card would otherwise be able to stop a
        job belonging to a conversation the user is not looking at.
        """
        def go():
            job = self.w._bg_get(jid)
            if job is None:
                return {"ok": False,
                        "error": "it is not running in this app session anymore"}
            if job.chat_id != (self.w.current_chat_id or ""):
                return {"ok": False, "error": "it belongs to a different conversation"}
            return self.w._bg_kill(jid)
        r = self._call(go)
        return r if isinstance(r, dict) else {"ok": False, "error": "the app did not answer"}

    def panel_agent_report(self, run_id: str) -> dict:
        """The full report of one subagent run. Fetched on click, never per push."""
        r = self._call(lambda: self.w._panel_agent_report(self.w.current_chat_id or "",
                                                           run_id))
        return r if isinstance(r, dict) else {"ok": False, "task": "", "state": "error",
                                              "report": "",
                                              "note": "the app did not answer"}

    def review_last_changes(self, cid: str) -> dict:
        return self._call(lambda: self.w._mr_repeat(cid))

    def panel_agent_transcript(self, run_id: str, since: int = 0) -> dict:
        """Agent-team Batch C: one agent's transcript after seq `since` - a DELTA, polled only
        while its card is open and it is still working. Containment is enforced app-side."""
        r = self._call(lambda: self.w._panel_agent_transcript(self.w.current_chat_id or "",
                                                               run_id, since))
        return r if isinstance(r, dict) else {"ok": False, "entries": [], "next": 0,
                                              "changed": False, "live": False,
                                              "note": "the app did not answer"}

    # ── Agent-team Batch D: the agent window talks back ──────────────────────────────────
    def panel_agent_message(self, run_id: str, text: str) -> dict:
        """The user writes to an agent from its window (the lead is cc'd app-side)."""
        r = self._call(lambda: self.w._panel_agent_message(self.w.current_chat_id or "",
                                                            run_id, text))
        return r if isinstance(r, dict) else {"ok": False, "note": "the app did not answer"}

    def panel_agent_control(self, run_id: str, action: str) -> dict:
        """Stop / Retire / open workspace, from the agent window's header."""
        r = self._call(lambda: self.w._panel_agent_control(self.w.current_chat_id or "",
                                                            run_id, action))
        return r if isinstance(r, dict) else {"ok": False, "note": "the app did not answer"}

    # ── Agent-team Batch F: the Changes tab ─────────────────────────────────────────────────
    def panel_agent_changes(self, run_id: str) -> dict:
        """The agent's workspace diff, on demand, with each file's apply status."""
        r = self._call(lambda: self.w._panel_agent_changes(self.w.current_chat_id or "", run_id))
        return r if isinstance(r, dict) else {"ok": False, "note": "the app did not answer"}

    def panel_agent_apply(self, run_id: str, files: Any = None) -> dict:
        """The user applies an agent's changes (all that apply cleanly, or the named files)."""
        r = self._call(lambda: self.w._panel_agent_apply(self.w.current_chat_id or "", run_id,
                                                          files))
        return r if isinstance(r, dict) else {"ok": False, "note": "the app did not answer"}

    def panel_agent_permission(self, run_id: str, choice: str) -> dict:
        """The user's answer to an agent's permission card: once | always | deny."""
        r = self._call(lambda: self.w._agent_answer_permission(self.w.current_chat_id or "",
                                                                run_id, choice))
        return r if isinstance(r, dict) else {"ok": False, "note": "the app did not answer"}

    # ── Agent-team Batch G: pop an agent out into its own window (D3) ─────────────────────
    def panel_agent_popout(self, run_id: str) -> dict:
        """Open one agent's window as a separate OS window, pinned to THIS chat and agent - so it
        keeps following that agent when the main window switches conversation. A second click on
        the same agent brings its window forward instead of opening another."""
        rid = str(run_id or "")
        info = self._call(lambda: self.w._panel_agent_popout_info(self.w.current_chat_id or "",
                                                                   rid))
        if not isinstance(info, dict) or not info.get("ok"):
            return {"ok": False, "note": (info or {}).get("note") if isinstance(info, dict)
                    else "the app did not answer"}
        pops = self.__dict__.setdefault("_popouts", {})
        old = pops.get(rid)
        if old is not None:
            try:
                old.restore()
                old.show()
            except Exception:
                pass
            return {"ok": True, "note": "already open - brought to the front"}
        if webview is None:
            return {"ok": False, "note": "pywebview is not available"}
        api = PopoutApi(self, str(info.get("chat_id") or ""), rid)
        try:
            import window_layout
            win = window_layout.create(webview.create_window, "agent", 560,720,
                title="Agent %s - %s" % (str(info.get("title") or rid).strip(), app.APP_NAME),
                html=with_edit_menu(with_font(POPOUT_HTML, _font_int(self.w.settings, "ui_font_size", 12))), js_api=api, min_size=(360, 300),
                text_select=True)
        except Exception as e:
            return {"ok": False, "note": "could not open a window: %s" % e}
        pops[rid] = win

        def _gone(rid=rid):
            pops.pop(rid, None)
        try:
            win.events.closed += _gone
        except Exception:
            pass
        return {"ok": True, "note": "opened in its own window"}

    def _popouts_close(self) -> None:
        """Main window closing: take every pop-out with it. Never raises."""
        for win in list((self.__dict__.get("_popouts") or {}).values()):
            try:
                if hasattr(win,"_desk_layout"):
                    win._desk_layout.save()
                win.destroy()
            except Exception:
                pass

    def set_agent_autowake(self, on: Any) -> dict:
        r = self._call(lambda: self.w._set_agent_autowake(on))
        return r if isinstance(r, dict) else {"ok": False}

    def composer_typing(self) -> dict:
        """The page reports typing, so auto-wake never starts a turn while the user types.
        Plain attribute write - no _call round trip on every keystroke batch."""
        self.w._composer_t = time.time()
        return {"ok": True}

    def image_full(self, path: str) -> dict:
        """The full-resolution original behind an embedded thumbnail, for the lightbox.

        Fetched on click, never per push: shipping every original inside the transcript would put
        megabytes on every 20 Hz repaint. Returns {"uri": ""} rather than an error when there is
        nothing better to show, so the page keeps the thumbnail it already has.
        """
        uri = self._call(lambda: self.w._image_full_uri(str(path or "")))
        return {"uri": uri if isinstance(uri, str) else ""}

    def panel_diff(self, turn_id: str, path: str) -> dict:
        """The before/after diff for one file of one turn. Fetched on click, never per push."""
        r = self._call(lambda: self.w._panel_diff(self.w.current_chat_id or "",
                                                  str(turn_id or ""), str(path or "")))
        return r if isinstance(r, dict) else {"ok": False, "state": "error", "diff": "",
                                              "note": "the app did not answer"}

    def compact_now(self) -> dict:
        """v1.2.179: the Context tab's "Compact now" (owner, NEXT_UP #1). Delegates to the app's
        compact_now_clicked, which runs the same compaction as the automatic one."""
        r = self._call(lambda: self.w.compact_now_clicked())
        return self._state_or(r)

    def revert_turn(self) -> dict:
        """Undo the most recent checkpointed turn.

        DELEGATES to the inherited _on_revert_clicked() rather than reimplementing it here: that
        method already confirms, blocks while a turn is running, calls _checkpoint_restore (which
        owns the containment rules - snapshot must be inside the store, sha256 must match) and
        renders the per-file report. Forking it in the web layer would put two copies of a
        destructive path in the codebase. messagebox is already routed to the web modal.
        """
        r = self._call(lambda: self.w._on_revert_clicked())
        return self._state_or(r)      # full refresh: the manifest just changed
    def set_chats_grouped(self, on: Any) -> dict:
        """Group / ungroup the chat list by project. Saved in the setter (SOW 7a)."""
        def go():
            return _persist_setting(self.w, "chats_grouped", bool(on))
        return self._ok_or(self._call(go))
    def toggle_sidebar(self) -> dict:
        """☰ - show or hide the chat list. Delegates to the inherited deskpilot method so the
        page never holds its own idea of whether the sidebar is open."""
        self._call(lambda: self.w.toggle_sidebar())
        return {"ok": True}

    def toggle_prompt(self) -> dict:
        def go():
            k = "custom_system_prompt_enabled"
            self.w.settings[k] = not bool(self.w.settings.get(k, False))
            app.save_settings(self.w.settings)
            try:
                self.w.prompt_var.set(self.w.settings[k])
                self.w._sync_prompt_check()
            except Exception:
                pass
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def toggle_mcp_group(self, server: str) -> dict:
        """Click a server header: fold or unfold that server's tools in the strip.

        Delegates to the app's own `_mcp_toggle_collapsed`, which persists `mcp_bar_expanded` and
        rebuilds. Deliberately not reimplemented over `settings["tool_permissions"]`: the Tk bar reads
        the same list, so a second write path here would have the two UIs disagree about what is open
        within one session.
        """
        def go():
            self.w._mcp_toggle_collapsed(str(server))
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    # Both bulk controls live on Api, not WebApp: the page reaches them through the bridge, and a
    # method on the wrong class is invisible to it (the suite caught that as an AttributeError).
    def set_mcp_group_perm(self, server: str, level: str = "next") -> dict:
        """Bulk-set every tool of one MCP server, the way 'Tools off' bulk-sets the whole strip.

        Snapshots the previous per-tool mix FIRST, under its own key, so a bulk change is reversible
        instead of destroying a mix the user tuned tool by tool. `tools_off_snapshot` is deliberately
        left alone: the two bulk features must not read each other's key, or restoring one would
        silently clobber the other.
        """
        def go():
            names = [n for n, (s, _r) in (getattr(self.w, "_mcp_tool_map", {}) or {}).items()
                     if s == server]
            if not names:
                self.w._set_status("\U0001f510 no tools for server %s" % server)
                return
            tp = self.w.settings.setdefault("tool_permissions", {})
            want = str(level)
            if want == "next":
                # Cycle from the group's shared level. A mixed group has no single "current", so it
                # steps to the first level in the app's own PERM_CYCLE rather than guessing.
                cur = {tp.get(n, app.DEFAULT_PERMS.get(n, "ask")) for n in names}
                want = (next(iter(cur)) if len(cur) == 1 else None)
                try:
                    want = app.PERM_CYCLE[(app.PERM_CYCLE.index(want) + 1)
                                          % len(app.PERM_CYCLE)] if want else app.PERM_CYCLE[0]
                except ValueError:
                    want = app.PERM_CYCLE[0]
            elif want not in app.PERM_CYCLE:
                self.w._set_status("\U0001f510 unknown permission %r" % level)
                return
            prev = self.w.settings.setdefault("mcp_group_snapshot", {})
            prev[server] = {n: tp.get(n, app.DEFAULT_PERMS.get(n, "ask")) for n in names}
            for n in names:
                tp[n] = want
            app.save_settings(self.w.settings)
            self.w._set_status("\U0001f510 %s: all %d tool(s) %s"
                               % (server, len(names), app.PERM_HINT.get(want, want)))
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def restore_mcp_group_perm(self, server: str) -> dict:
        """Undo a bulk change to one server: back to the mix saved just before it."""
        def go():
            prev = (self.w.settings.get("mcp_group_snapshot") or {}).get(server)
            if not prev:
                self.w._set_status("\U0001f510 nothing to undo for %s" % server)
                return
            tp = self.w.settings.setdefault("tool_permissions", {})
            tp.update(prev)
            self.w.settings.get("mcp_group_snapshot", {}).pop(server, None)
            app.save_settings(self.w.settings)
            self.w._set_status("\U0001f510 %s: restored each tool's own permission" % server)
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    # ── v1.2.145: the strip's own fold, and built-in tool groups (TOOL_GROUPS) ──────────────────
    def toggle_tools_strip(self) -> dict:
        """Click the "Tools" heading: fold the whole strip down to it, or open it again. Only what
        the strip SHOWS changes - every tool keeps its permission and stays in the request."""
        def go():
            _persist_setting(self.w, "tools_strip_collapsed",
                             not bool(self.w.settings.get("tools_strip_collapsed")))
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def toggle_tool_group(self, group: str) -> dict:
        """Click a built-in group's arrow: fold or unfold its chips. Permissions are untouched."""
        def go():
            key = str(group or "")
            if not self.w._tool_group_members(key):
                self.w._set_status("\U0001f510 no tool group %s" % key)
                return
            cur = self.w._tool_groups_expanded()
            new = [k for k in cur if k != key] if key in cur else cur + [key]
            _persist_setting(self.w, "tool_groups_expanded", new)
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def set_tool_group_perm(self, group: str, level: str = "next") -> dict:
        """Click a built-in group's name: set every member at once, exactly like an MCP server's
        header (set_mcp_group_perm) - the previous per-tool mix is saved first, under its OWN key,
        so shift-click can put it back."""
        def go():
            key = str(group or "")
            names = self.w._tool_group_members(key)
            if not names:
                self.w._set_status("\U0001f510 no tool group %s" % key)
                return
            tp = self.w.settings.setdefault("tool_permissions", {})
            want = str(level)
            if want == "next":
                cur = {tp.get(n, app.DEFAULT_PERMS.get(n, "ask")) for n in names}
                want = (next(iter(cur)) if len(cur) == 1 else None)
                try:
                    want = app.PERM_CYCLE[(app.PERM_CYCLE.index(want) + 1)
                                          % len(app.PERM_CYCLE)] if want else app.PERM_CYCLE[0]
                except ValueError:
                    want = app.PERM_CYCLE[0]
            elif want not in app.PERM_CYCLE:
                self.w._set_status("\U0001f510 unknown permission %r" % level)
                return
            prev = self.w.settings.setdefault("tool_group_snapshot", {})
            prev[key] = {n: tp.get(n, app.DEFAULT_PERMS.get(n, "ask")) for n in names}
            for n in names:
                tp[n] = want
            app.save_settings(self.w.settings)
            self.w._set_status("\U0001f510 %s: all %d tool(s) %s"
                               % (key, len(names), app.PERM_HINT.get(want, want)))
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def restore_tool_group_perm(self, group: str) -> dict:
        """Shift-click a built-in group's name: back to the mix saved before the bulk change."""
        def go():
            key = str(group or "")
            prev = (self.w.settings.get("tool_group_snapshot") or {}).get(key)
            if not prev:
                self.w._set_status("\U0001f510 nothing to undo for %s" % key)
                return
            self.w.settings.setdefault("tool_permissions", {}).update(prev)
            self.w.settings.get("tool_group_snapshot", {}).pop(key, None)
            app.save_settings(self.w.settings)
            self.w._set_status("\U0001f510 %s: restored each tool's own permission" % key)
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def cycle_perm(self, name: str) -> dict:
        """Click a chip: allow -> ask -> off, in the app's own PERM_CYCLE order.

        Uses PERM_CYCLE rather than a literal list so a fourth level added to the app
        is picked up here automatically instead of silently skipping.
        """
        def go():
            # Studio first, exactly as the Tk chip does. A red chip in Studio is not a stored
            # "off" - it is a tool the MODE is withholding - and clicking it means "re-admit
            # this tool for this chat". Without these two branches the web chip cycled the
            # stored permission instead: the chip stayed red because Studio was still
            # withholding, the user's real default permission was silently overwritten, and
            # clicking again did not help. _tool_chip_state already paints from the
            # withholding predicate, so the two sides disagreed about one click.
            off_setting = self.w.settings.get("studio_tools_off", True)
            if app.studio_tool_withheld(self.w._studio_chat_view(), name, off_setting):
                self.w._toggle_studio_grant(name)
                self.w._chrome_dirty = True
                self.w._set_status("\U0001F510 %s: granted for this chat" % name)
                return
            if (self.w._studio_active() and off_setting
                    and name in app.studio_tool_grants(self.w.current_chat())):
                self.w._toggle_studio_grant(name)      # revoke the grant
                self.w._chrome_dirty = True
                self.w._set_status("\U0001F510 %s: grant revoked for this chat" % name)
                return
            tp = self.w.settings.setdefault("tool_permissions", {})
            cur = tp.get(name, app.DEFAULT_PERMS.get(name, "ask"))
            try:
                nxt = app.PERM_CYCLE[(app.PERM_CYCLE.index(cur) + 1) % len(app.PERM_CYCLE)]
            except ValueError:
                nxt = app.PERM_CYCLE[0]
            tp[name] = nxt
            app.save_settings(self.w.settings)
            self.w._set_status(
                "🔐 %s: %s" % (name, app.PERM_HINT.get(nxt, nxt)))
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def toggle_tools_off(self, checked: bool = True) -> dict:
        """The 'Tools off' checkbox. Snapshots on check, restores the snapshot on uncheck."""
        def go():
            if checked:
                self.w._set_all_tools_off()
            else:
                self.w._restore_tools_snapshot()
        r = self._call(go)
        return self._state_or(r)

    def keep_going(self, what: str, cid: str = "", hours=None) -> dict:
        """The switch, the window and the line of Keep going."""
        w, keep = self.w, app.keep

        def go():
            chat = w.chats["chats"].get(cid)
            if cid and chat is None:
                return {"error": "This chat is gone."}
            if what == "form":
                return w._keep_form(cid)
            if what == "start":
                project = (chat or {}).get("project") or (w._pending_project if chat is None else "")
                if not project and not (chat or {}).get("messages"):
                    return {"error": "Write in the chat first what should be done. Then turn Keep going on."}
                if chat is None:
                    w.new_chat()
                    chat = w.current_chat()
                if not chat["messages"] and chat.get("title") in (None, "", "New Chat"):
                    chat["title"] = project                            # a name that no model replaces
                    w._refresh_chat_list()
                hours_ = _keep_hours(hours)
                done = w._keep_start(cid or w.current_chat_id, hours_)
                if done and w.settings.get("keep_hours") != hours_:
                    w.settings["keep_hours"] = hours_
                    app.save_settings(w.settings)
            elif what == "more":
                done = w._keep_more(cid)
                if not done and (w._keep_run(cid) or {}).get("state") == "on":
                    return {"error": "Keep going works for %d hours at most." % keep.MOST}
            elif what == "go_on":
                done = w._keep_go_on(cid)
            elif what in ("pause", "off"):
                done = w._keep_run(cid) is not None
                if done:
                    (w._keep_pause if what == "pause" else w._keep_off)(cid)
            else:
                done = False
            return {} if done else {"error": "Keep going has changed in the meantime. Look at it again."}
        r = self._call(go)
        return r if isinstance(r, dict) and r else self._state_or(r)

    def toggle_reviews_off(self, checked: bool = True) -> dict:
        """The 'Reviews off' checkbox of the chat on screen."""
        r = self._call(lambda: self.w._set_reviews_off(bool(checked)))
        return self._state_or(r)

    def set_perm(self, mode: str) -> dict:
        """Legacy single-value setter. Kept because a dict-shaped tool_permissions is
        what the app actually stores; assigning a bare string raises on the next
        save_settings() call (tp.setdefault on a str).
        """
        def go():
            if isinstance(mode, dict):
                self.w.settings["tool_permissions"] = dict(mode)
            elif mode == "all_off":
                self.w._set_all_tools_off()
            elif mode == "all_ask":
                self.w.settings["tool_permissions"] = {
                    n: "ask" for n in app.DEFAULT_PERMS}
                self.w.settings.pop("tools_off_snapshot", None)
                app.save_settings(self.w.settings)
            else:
                return
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def search(self, text: str) -> dict:
        def go():
            self.w.chat_search._value = text or ""
            # Call the app's own handler so the title filter, the debounce and the
            # body-search scheduling are all its existing logic.
            self.w._on_chat_search()
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def search_commit(self) -> dict:
        """Enter in the search box: open the top match, then clear. The app's handler."""
        def go():
            self.w._chat_search_enter()
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def open_hit(self, cid: str) -> dict:
        def go():
            self.w._clear_chat_search()
            self.w.load_chat(str(cid), force=True)
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def open_settings(self) -> dict:
        # Already WebView2 and already a separate process, so it works from here.
        self._call(self.w.open_settings)
        return {"ok": True}

    def attach(self, chat_id=None) -> dict:
        def go():
            if chat_id is not None and chat_id != (self.w.current_chat_id or ""):
                return {"ok": False, "error": "Chat changed. Pick the file again."}
            self.w.attach_files()
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def attach_data(self, name: str, b64: str, chat_id=None) -> dict:
        """v1.2.161: a file dropped on, or pasted into, the composer.

        The page cannot hand over a path (WebView2 does not expose one for a drop or a paste),
        so it sends the bytes. They are written under the temp folder with the original name -
        the chip shows that name and the attachment path reads it like any other file.
        """
        import base64
        import tempfile
        import uuid
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_",
                      os.path.basename(str(name or "")).strip()).strip(" .") or "pasted.png"
        try:
            data = base64.b64decode(str(b64 or ""))
        except Exception as e:                                  # noqa: BLE001
            return {"ok": False, "error": "could not read %s: %s" % (safe, e)}
        if not data:
            return {"ok": False, "error": "%s is empty" % safe}
        if len(data) > ATTACH_DATA_MAX:
            return {"ok": False, "error": "%s is over %d MB - attach it with the paperclip"
                    % (safe, ATTACH_DATA_MAX // (1024 * 1024))}
        folder = Path(tempfile.gettempdir()) / "deskpilot_drops" / uuid.uuid4().hex[:8]

        def go():
            if chat_id is not None and chat_id != (self.w.current_chat_id or ""):
                return {"ok": False, "error": "Chat changed. Drop the file again."}
            folder.mkdir(parents=True, exist_ok=True)
            p = folder / safe
            p.write_bytes(data)
            self.w._attachments.append(p)
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def remove_attachment(self, path: str, chat_id=None) -> dict:
        def go():
            if chat_id is not None and chat_id != (self.w.current_chat_id or ""):
                return {"ok": False, "error": "Chat changed. Attachment left in place."}
            try:
                self.w._remove_attachment(Path(path))
            except Exception:
                pass
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def mic(self, what: str = "") -> dict:
        """Dictation: the button turns it on and off, "close" hides why it failed."""
        def go():
            self.w.toggle_mic(str(what))
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def tts(self) -> dict:
        def go():
            self.w.toggle_tts()
            self.w._chrome_dirty = True
        r = self._call(go)
        return self._state_or(r)

    def aloud(self, what: str, speed=None) -> dict:
        def go():
            self.w.aloud(str(what), speed)
            self.w._chrome_dirty = True
        return self._state_or(self._call(go))

    def hook(self, tag: str) -> dict:
        """Run the app's own <Button-1> handler for a transcript tag.

        Accordion headers, inline links and code buttons are all bound to tags by the
        existing renderer (tag_bind). Rather than reimplement what a click means in JS -
        which would fork the collapse/archive bookkeeping - the page reports WHICH tag
        was clicked and the app runs the handler it already has.
        """
        def go():
            fn = self.w.chat_text.tag_bind(tag, "<Button-1>")
            if fn is None:
                return {"ok": False, "error": "no handler for %s" % tag}
            try:
                fn(None)
            except Exception as e:
                return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
            self.w._chrome_dirty = True
            return {"ok": True}
        r = self._call(go)
        if isinstance(r, dict) and r.get("error"):
            return r
        # The handler mutated the buffer (arrow glyph, elide flag), so the caller needs
        # the fresh HTML, not just chrome.
        out = self._state()
        out["html"] = self._call(lambda: self.w._html.render(self.w.chat_text))
        return out

    def copy_text(self, text: str) -> dict:
        return {"ok": bool(_win_clipboard_set(str(text)))}

    def open_url(self, url: str) -> dict:
        """Open a transcript link in the default browser.

        Marshalled to the UI thread because the shared opener writes the status bar
        ("🔗 Opened …"), and it is the SAME method the Tk shell calls, so the http(s)
        scheme guard cannot drift between the two. The page also refuses non-http(s)
        before calling; this is the guard that actually matters, because it sits at
        the one point that reaches the OS.
        """
        r = self._call(self.w._open_url, str(url or ""))
        return r if self._is_error(r) else {"ok": bool(r)}

    def paste_text(self) -> dict:
        return {"text": _win_clipboard_get() or ""}

    # ── composer spellcheck ────────────────────────────────────────────────
    #
    # Corrections are served by the app's OWN engine, not Chromium's. Measured
    # reason (2026-11-13, _scratch/_probe6_menu.py): WebView2's native menu - the
    # only place Chromium renders suggestions - also carries Back / Reload /
    # Save as / Print, and a stray Reload from the composer would wipe an unsent
    # draft. That menu is off because pywebview sets
    # Settings.AreDefaultContextMenusEnabled = False (edgechromium.py:288); we
    # CAN flip just that flag with DevTools and accelerator keys still off
    # (_scratch/_probe_native_menu4.py), so this is a product decision, not a
    # technical limit. Chromium also exposes no API to read its suggestions or
    # filter that menu (Microsoft's IContextMenuTarget2 spec is still unmerged),
    # and its dictionary does not know settings["spellcheck_words"] anyway.
    #
    # The engine is built here instead of via DeskpilotApp._spell_ensure_engine
    # because that one finishes in _spell_rescan, which drives Tk tag_add /
    # tag_remove on input_text - a path the web shell never wired up.

    def _spell_engine(self):
        """The app's shared SpellChecker, or None while it is still being built.

        Delegates to WebApp._ensure_spell_engine, which starts the build at
        startup; this is just the accessor the bridge calls.
        """
        return self.w._ensure_spell_engine()

    def spell_at(self, text: Any, offset: Any) -> dict:
        """The flagged word around `offset`, with candidate corrections.

        Read-only: nothing changes until the user clicks a suggestion. Returns
        {} when the word is fine, unknown to us, or the engine is still loading.
        """
        eng = self._spell_engine()
        if eng is None:
            return {}
        text = str(text or "")
        try:
            off = int(offset)
        except (TypeError, ValueError):
            return {}
        if not (0 <= off <= len(text)):
            return {}
        hits = app.spell_scan(text, eng,
                              self.w.settings.get("spellcheck_words") or [])
        for s, e, word in hits:
            if s <= off <= e:
                return {"word": word, "start": s, "end": e,
                        "sugg": app.spell_suggestions(word, eng)}
        return {}

    def spell_add_word(self, word: Any) -> dict:
        """Persist to settings["spellcheck_words"] - the same list the Tk build
        wrote, so both builds keep sharing one user dictionary."""
        word = str(word or "").strip()
        if not word:
            return {"ok": False}

        # Through _call, like every other mutating bridge method. pywebview invokes Api on its
        # OWN worker thread, so the old body mutated w.settings and rewrote the store from
        # there while the pump thread was reading the same dict and the turn path was saving
        # it. Invisible at one word per click; a real race when a turn happens to be saving.
        # The class docstring says this is required - this was the one method that did not.
        def go():
            w = self.w
            words = [str(x) for x in (w.settings.get("spellcheck_words") or [])]
            if word.lower() not in {x.lower() for x in words}:
                words.append(word)
                w.settings["spellcheck_words"] = sorted(words, key=str.lower)
                app.save_settings(w.settings)
            return {"ok": True, "count": len(words)}

        r = self._call(go)
        return r if isinstance(r, dict) else {"ok": False, "error": str(r)}

    # ── dialog answers ────────────────────────────────────────────────────
    def dialog_answer(self, key: str, value: Any) -> dict:
        if self.w._dialogs is not None:
            self.w._dialogs.answer(str(key), value)
        return {"ok": True}

    def close(self) -> dict:
        threading.Thread(target=self.w.on_close, daemon=True).start()
        return {"ok": True}


from main_geometry import _split_geometry, _geometry_string, _on_a_screen, remember_geometry


def _web_profile(live_dir: Path) -> Path:
    """Give the web build its OWN data dir, seeded from a copy of the live one.

    Why not just run on the live store: the shell is new code and it saves chats. A bug
    in the save path would damage 66 real conversations, and "it keeps versioned
    backups" is a recovery plan, not a safety plan. Running against a copy means a
    first-launch bug costs a copy. This is the same isolation the Next settings window
    used, and it is why that work was safe to try.

    Chats ARE copied here (unlike Next, which skipped them): the point of this launch is
    to see real transcripts render, and a welcome screen proves nothing about the
    renderer.
    """
    prof = runtime.profile_root("DeskpilotWeb")
    prof.mkdir(parents=True, exist_ok=True)
    for name in ("deskpilot_settings.json", "deskpilot_chats.json"):
        dst = prof / name
        if name == "deskpilot_chats.json" and dst.with_suffix(".sqlite3").exists() and "--resync" not in sys.argv:
            continue
        srcf = live_dir / name
        if srcf.exists() and (not dst.exists()
                              or dst.stat().st_size == 0
                              or "--resync" in sys.argv):
            try:
                import json
                import shutil
                # Parse before adopting. The app's own loader refuses unparseable JSON and
                # starts EMPTY, which is survivable in general and dangerous here: this copy
                # runs on first launch, so a truncated source would land as an empty profile
                # that the app then treats as truth - opening with zero conversations and
                # saving that emptiness back, with the real history left only in a folder
                # nobody looks at. Refuse the copy instead of seeding a blank.
                json.loads(srcf.read_text(encoding="utf-8"))
                shutil.copy2(srcf, dst)
                print("[web] seeded %s from the live store (%s B)"
                      % (name, f"{dst.stat().st_size:,}"))
            except Exception as e:
                print("[web] could not copy %s: %s" % (name, e))
    return prof


def _settings_window_child(argv: List[str]) -> int:
    """``--settings-window`` in the WEB build: open the Settings child and nothing else.

    ``open_settings()`` re-enters this executable with that flag, and in a FROZEN build
    ``web_main.main()`` IS the entry point - ``deskpilot.py``'s own dispatch never runs.
    Without this branch the child fell straight through and opened a SECOND APP WINDOW
    instead of Settings: the Settings button looked dead while a duplicate process
    fought the same chat store for the instance lock. Dispatched before the lock and
    before WebApp() for the same reason deskpilot.py dispatches it before acquiring it -
    this child IS a second process on the profile, and it must not load the chat store.

    The parent always passes ``--settings-file`` (its own resolved path), which is what
    makes the child edit the store the running app is using. If it is somehow absent,
    fall back to the WEB profile rather than the module default - the default resolves
    to %LOCALAPPDATA%\\Deskpilot, i.e. the Tk store, and a Settings save would have
    written the wrong profile.
    """
    target = None
    for i, a in enumerate(argv):
        if a == "--settings-file" and i + 1 < len(argv):
            target = argv[i + 1]
            break
    live = Path(app.resolve_data_dir())
    prof = Path(target).parent if target else _web_profile(live)
    app.DATA_DIR = prof
    app.SETTINGS_FILE = prof / "deskpilot_settings.json"
    app.CHATS_FILE = prof / "deskpilot_chats.json"
    app.GEN_DIR = prof / "generated_images"
    app.use_project_folder(prof, copy=False)
    return app._run_settings_window_child(prof)


class PopoutApi(EditClipboard):
    """Agent-team Batch G: the bridge of ONE popped-out agent window.

    Pinned to the chat and agent it was opened for (the main window's current chat may change
    under it), and limited to what the in-app agent window can do: read the transcript, talk to
    the agent, answer its permission card, stop / retire / restart it. Every call goes through
    the same app methods - and the same containment checks - as the in-app window. Attributes
    are underscored so pywebview exposes only the methods."""

    def __init__(self, main_api: "Api", chat_id: str, run_id: str):
        self._m = main_api
        self._cid = chat_id
        self._rid = run_id

    def _ask(self, fn) -> dict:
        r = self._m._call(fn)
        return r if isinstance(r, dict) else {"ok": False, "note": "the app did not answer"}

    def state(self, since: int = 0) -> dict:
        return self._ask(lambda: self._m.w._panel_agent_transcript(self._cid, self._rid, since))

    def report(self) -> dict:
        return self._ask(lambda: self._m.w._panel_agent_report(self._cid, self._rid))

    def message(self, text: str) -> dict:
        return self._ask(lambda: self._m.w._panel_agent_message(self._cid, self._rid, text))

    def control(self, action: str) -> dict:
        act = str(action or "")
        if act not in ("stop", "retire", "restart", "open"):
            return {"ok": False, "note": "not a control this window offers"}
        return self._ask(lambda: self._m.w._panel_agent_control(self._cid, self._rid, act))

    def permission(self, choice: str) -> dict:
        return self._ask(lambda: self._m.w._agent_answer_permission(self._cid, self._rid, choice))


# The pop-out page. Embedded rather than a file beside web_ui.html so the installer bundles it with
# no new entry. Self-contained: polls its own bridge (state) - once a second while the agent works,
# every 4 s while it is idle (it may get a follow-up) - and appends only the DELTA, like the panel.
POPOUT_HTML = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Agent</title>
<style>
:root{--fs:12px;--bg:#16181d;--fg:#d8dbe2;--mut:#8b919e;--line:#2c3039;--card:#1e2128;--ok:#4caf50;
--bad:#e06c6c;--wait:#d9a33a;--acc:#5b8def}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:calc(var(--fs)*13/12)/1.45 "Segoe UI",system-ui,sans-serif;
display:flex;flex-direction:column;height:100vh}
#head{padding:10px 12px;border-bottom:1px solid var(--line)}
#title{font-weight:600;font-size:calc(var(--fs)*14/12)}
#sub{color:var(--mut);font-size:var(--fs);margin-top:2px}
#st{display:inline-block;padding:0 6px;border-radius:8px;font-size:calc(var(--fs)*11/12);margin-left:6px;
border:1px solid var(--line)}
#st.wait{color:var(--wait);border-color:var(--wait)}#st.bad{color:var(--bad);border-color:var(--bad)}
#st.live{color:var(--acc);border-color:var(--acc)}
#ctl{margin-top:6px;display:flex;gap:6px;flex-wrap:wrap}
button{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:6px;
padding:3px 10px;font:inherit;cursor:pointer}
button.go{border-color:var(--acc)}button.danger{border-color:var(--bad)}
button:disabled{opacity:.5;cursor:default}
#pend{margin:8px 12px 0;padding:8px;border:1px solid var(--wait);border-radius:8px;display:none}
#log{flex:1;overflow:auto;padding:8px 12px}
.e{margin:6px 0;padding:6px 8px;border-radius:6px;background:var(--card)}
.lab{color:var(--mut);font-size:calc(var(--fs)*11/12);margin-bottom:2px}
.pre{white-space:pre-wrap;word-break:break-word}
.e.err{border-left:3px solid var(--bad)}.e.hung{border-left:3px solid var(--bad)}
.e.q{border-left:3px solid var(--wait)}.e.user{border-left:3px solid var(--acc)}
details summary{cursor:pointer;color:var(--mut)}
#comp{border-top:1px solid var(--line);padding:8px 12px;display:none}
textarea{width:100%;background:var(--card);color:var(--fg);border:1px solid var(--line);
border-radius:6px;padding:6px;font:inherit;resize:vertical}
#crow{display:flex;justify-content:space-between;align-items:center;color:var(--mut);
font-size:calc(var(--fs)*11/12);margin-top:4px}
#rev{margin:8px 12px 0;padding:8px;border:1px solid var(--line);border-radius:8px;display:none}
#rev .b{font-size:calc(var(--fs)*11/12);padding:0 6px;border:1px solid var(--line);border-radius:6px;margin-left:6px}
#rev .b.run{color:var(--wait);border-color:var(--wait)}#rev .b.find{color:var(--bad);border-color:var(--bad)}
#rev .rv{margin:3px 0;font-size:var(--fs)}#rev .rv.bad{color:var(--bad)}
#rev .pre{max-height:32vh;overflow:auto;margin-top:6px;font-size:var(--fs)}
#toast{position:fixed;bottom:10px;left:50%;transform:translateX(-50%);background:#000c;
padding:6px 12px;border-radius:6px;display:none}
</style></head><body>
<div id="head"><div id="title">Agent<span id="st"></span></div><div id="sub">Connecting…</div>
<div id="ctl"></div></div>
<div id="pend"></div>
<div id="rev"></div>
<div id="log"></div>
<div id="comp"><textarea rows="2" placeholder="Tell the agent something (the assistant is cc'd)…"></textarea>
<div id="crow"><span>Ctrl+Enter sends.</span><button class="go" id="send">Send</button></div></div>
<div id="toast"></div>
<script>
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const KEEP = 400;
let P = {next: 0, entries: [], live: false, state: "", loaded: false, timer: null, busy: false};
function api() { return (window.pywebview && window.pywebview.api) || null; }
function toast(t) {
  const el = $("toast"); el.textContent = t; el.style.display = "block";
  clearTimeout(toast._t); toast._t = setTimeout(() => { el.style.display = "none"; }, 3500);
}
function short(s, n) { s = String(s || "").replace(/\s+/g, " ").trim();
  return s.length > n ? s.slice(0, n - 1) + "…" : s; }
function entryHtml(e, results) {
  const t = e.text || "";
  switch (e.kind) {
    case "brief": return '<details class="e"><summary>Brief (what the agent was told)</summary>'
      + '<div class="pre">' + esc(t) + '</div></details>';
    case "checkpoint": {
      const phase = e.phase === "compact" ? " · context compacted" : e.phase === "trim" ? " · older results shortened" : "";
      return '<details class="e" data-checkpoint="' + esc(e.seq) + '"><summary>Agent checkpoint' + phase
        + '</summary><div class="pre">' + esc(t) + '</div></details>';
    }
    case "task": return '<div class="e"><div class="lab">' + (e.followup ? "Task " + e.followup
      + " (follow-up)" : "Task") + (e.endpoint ? " · " + esc(e.endpoint) : "")
      + '</div><div class="pre">' + esc(t) + '</div></div>';
    case "message": case "inbox": return '<div class="e' + (e.sender === "user" ? " user" : "")
      + '"><div class="lab">' + (e.sender === "user" ? "You" : "The lead")
      + (e.kind === "inbox" ? " sent" : " → delivered") + '</div><div class="pre">' + esc(t) + '</div></div>';
    case "progress": return '<div class="e"><div class="lab">Check-in</div><div class="pre">' + esc(t) + '</div></div>';
    case "question": return '<div class="e q"><div class="lab">Asked the lead</div><div class="pre">' + esc(t) + '</div></div>';
    case "permission": return '<div class="e q"><div class="lab">Asked permission for ' + esc(e.name || "a tool")
      + '</div><div class="pre">' + esc(short(t, 300)) + '</div></div>';
    case "hung": return '<div class="e hung">⚠ May be stuck: ' + esc(t) + ' (nothing was killed)</div>';
    case "note": return '<div class="e"><div class="lab">' + esc(t) + '</div></div>';
    case "assistant": return '<div class="e"><div class="lab">Step ' + (e.step || "")
      + '</div><div class="pre">' + esc(t) + '</div></div>';
    case "call": { const r = results[e.id];
      return '<details class="e"><summary>' + esc(e.name || "tool") + " " + esc(short(e.args, 80))
        + (r ? " · " + esc(r.state || "ok") : (P.live ? " · running…" : "")) + '</summary><div class="pre">'
        + esc(e.args || "") + (r ? "\n\n── result ──\n" + esc(r.text || "") : "") + '</div></details>'; }
    case "result": return e.id && results._calls[e.id] ? "" : '<div class="e"><div class="lab">Result of '
      + esc(e.name || "a tool") + '</div><div class="pre">' + esc(t) + '</div></div>';
    case "error": return '<div class="e err"><div class="pre">' + esc(t) + '</div></div>';
    case "end": return '<div class="e' + (e.state === "done" ? "" : " err") + '"><div class="lab">Task ended: '
      + esc(e.state || "") + " · " + (e.steps || 0) + " steps · " + (e.calls || 0) + " tool calls"
      + (t ? " — " + esc(t) : "") + '</div></div>';
    default: return "";
  }
}
function render(r) {
  const busy = ["running", "queued", "waiting_on_lead", "waiting_permission"].indexOf(P.state) >= 0;
  $("title").firstChild.nodeValue = (r.agent ? r.agent + " " : "") + (r.name || "Agent");
  const st = $("st");
  st.textContent = r.hung ? "may be stuck" : ({waiting_on_lead: "asks the lead",
    waiting_permission: "needs your OK"}[P.state] || P.state || "");
  st.className = r.hung ? "bad" : (P.state.indexOf("waiting") === 0 ? "wait" : (busy ? "live" : ""));
  const bits = [];
  if (r.activity && busy) bits.push("now: " + short(r.activity, 120));
  bits.push((r.steps || 0) + " steps", (r.calls || 0) + " tool calls");
  if (r.spend) bits.push(r.spend);
  if (r.hung) bits.push("⚠ " + r.hung);
  if (r.note) bits.push(r.note);
  $("sub").textContent = bits.join(" · ");
  $("ctl").innerHTML = (r.can_stop ? '<button data-a="stop">Stop task</button>' : "")
    + (r.can_restart ? '<button data-a="restart">Restart</button>' : "")
    + (r.can_retire ? '<button class="danger" data-a="retire">Retire</button>' : "")
    + (r.workspace ? '<button data-a="open" title="' + esc(r.workspace) + '">Open workspace</button>' : "");
  const pe = $("pend");
  if (r.perm) {
    pe.style.display = "block";
    pe.innerHTML = '<div class="lab">Wants to run ' + esc(r.perm.tool || "a tool") + ' - waiting for you</div>'
      + '<div class="pre">' + esc(r.perm.command || r.perm.detail || "") + '</div><div id="ctl2" style="margin-top:6px;display:flex;gap:6px">'
      + '<button class="go" data-p="once">Allow once</button><button data-p="always">Always allow</button>'
      + '<button class="danger" data-p="deny">Deny</button></div>';
  } else if (r.question) {
    pe.style.display = "block";
    pe.innerHTML = '<div class="lab">Asks the lead (you may answer below)</div><div class="pre">' + esc(r.question) + '</div>';
  } else { pe.style.display = "none"; pe.innerHTML = ""; }
  $("comp").style.display = r.can_message ? "block" : "none";
  /* SOW H6: the Review section - the reviewers listed under this agent, each with what it
     found and its own bill, then the findings. */
  const rv = $("rev"), R = r.review;
  if (R) {
    rv.style.display = "block";
    rv.innerHTML = '<div class="lab">Review' + (R.round ? " (round " + R.round + ")" : "")
      + '<span class="b' + (R.state === "reviewing" ? " run" : (R.findings ? " find" : "")) + '">'
      + esc(R.badge || "") + '</span></div>'
      + (R.reviewers || []).map((v) => '<div class="rv' + (v.failed ? " bad" : "") + '"><b>'
        + esc(v.name) + '</b>' + (v.where ? " (" + esc(v.where) + ")" : "") + " - "
        + esc(v.result || (R.state === "reviewing" ? "reading its changes…" : "no answer"))
        + (v.spend ? " · " + esc(v.spend) : "") + '</div>').join("")
      + (R.note ? '<div class="lab">' + esc(R.note) + '</div>' : "")
      + (R.text ? '<div class="pre">' + esc(R.text) + '</div>' : "");
  } else { rv.style.display = "none"; rv.innerHTML = ""; }
  const log = $("log");
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
  const expanded = new Set(Array.from(log.querySelectorAll("[data-checkpoint][open]"), d => d.dataset.checkpoint));
  const focused = document.activeElement?.closest("#log [data-checkpoint]")?.dataset.checkpoint;
  const results = {_calls: {}};
  P.entries.forEach((e) => { if (e.kind === "result" && e.id) results[e.id] = e;
                             if (e.kind === "call" && e.id) results._calls[e.id] = 1; });
  log.innerHTML = P.entries.length ? P.entries.map((e) => entryHtml(e, results)).join("")
    : '<div class="lab">' + esc(r.note || (P.live ? "Starting…" : "Nothing was recorded.")) + '</div>';
  for (const d of log.querySelectorAll("[data-checkpoint]")) {
    if (expanded.has(d.dataset.checkpoint)) d.open = true;
    if (focused === d.dataset.checkpoint) d.querySelector("summary").focus({preventScroll:true});
  }
  if (atEnd) log.scrollTop = log.scrollHeight;
}
function poll() {
  P.timer = null;
  const a = api();
  if (!a) { P.timer = setTimeout(poll, 300); return; }
  if (P.busy) return;
  P.busy = true;
  a.state(P.next || 0).then((r) => {
    P.busy = false;
    if (!r || !r.ok) {
      $("sub").textContent = (r && r.note) || "this agent is not available any more";
      P.timer = setTimeout(poll, 4000);
      return;
    }
    const was = JSON.stringify([P.state, P.live, P.perm || null, P.question || "", P.hung || "",
                                P.spend || "", P.review || null]);
    if (r.entries && r.entries.length) {
      P.entries = P.entries.concat(r.entries);
      if (P.entries.length > KEEP) P.entries = P.entries.slice(-KEEP);
    }
    P.next = r.next || P.next || 0;
    P.live = !!r.live; P.state = r.state || "";
    /* the last-rendered values live on P: comparing r with r (as before) could never differ */
    P.perm = r.perm || null; P.question = r.question || ""; P.hung = r.hung || "";
    P.spend = r.spend || ""; P.review = r.review || null;
    const now = JSON.stringify([P.state, P.live, P.perm, P.question, P.hung, P.spend, P.review]);
    if (r.changed || !P.loaded || was !== now) render(r);
    P.loaded = true;
    P.timer = setTimeout(poll, P.live ? 1000 : 4000);
  }).catch(() => { P.busy = false; P.timer = setTimeout(poll, 4000); });
}
function kick() { if (P.timer) { clearTimeout(P.timer); P.timer = null; } poll(); }
document.addEventListener("click", (ev) => {
  const a = api(); if (!a) return;
  const c = ev.target.closest("[data-a]");
  if (c) {
    const act = c.getAttribute("data-a");
    if (act === "retire" && !window.confirm("Retire this agent? It leaves the team (its report and transcript stay).")) return;
    a.control(act).then((r) => { toast((r && r.note) || (r && r.ok ? "Done" : "Not done")); kick(); });
    return;
  }
  const p = ev.target.closest("[data-p]");
  if (p) { a.permission(p.getAttribute("data-p")).then((r) => { toast((r && r.note) || "Answered"); kick(); }); }
});
function send() {
  const a = api(); const ta = document.querySelector("#comp textarea");
  const text = (ta.value || "").trim(); if (!a || !text) return;
  $("send").disabled = true;
  a.message(text).then((r) => {
    $("send").disabled = false;
    if (r && r.ok) { ta.value = ""; toast(r.note || "Sent"); kick(); }
    else toast("Not sent: " + ((r && r.note) || "the app did not answer"));
  });
}
$("send").addEventListener("click", send);
document.querySelector("#comp textarea").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); send(); }
});
window.addEventListener("pywebviewready", kick);
poll();
</script></body></html>
"""


def clear_drops(drafts: dict) -> None:
    """Pasted and dropped files. What was sent is in its chat, so only a saved draft still needs its copy."""
    try:
        wanted = {Path(name).parent.name for names in drafts.values() for name in names}
        for folder in (Path(tempfile.gettempdir()) / "deskpilot_drops").iterdir():
            if folder.name not in wanted and time.time() - folder.stat().st_mtime > 86400:
                shutil.rmtree(folder, ignore_errors=True)
    except (OSError, TypeError, AttributeError):        # none yet, or a damaged session file
        pass


def linux_start() -> dict:
    """The name and picture that the desktop uses for the window. The name belongs to deskpilot.desktop in the menu."""
    if not sys.platform.startswith("linux"):
        return {}
    from qtpy.QtCore import QCoreApplication
    from qtpy.QtGui import QGuiApplication
    QCoreApplication.setApplicationName("DeskPilot")
    QGuiApplication.setDesktopFileName("deskpilot")
    return {"icon": str(_resource_dir() / "deskpilot.png")}


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--settings-window" in argv:
        return _settings_window_child(argv)
    if "--tk" in argv:
        # A/B escape hatch: the untouched Tk UI, from this same source tree.
        return app.main()
    if webview is None:
        print("pywebview is required for the web UI.  pip install pywebview\n"
              "Or run the Tk UI:  py -3 web_main.py --tk", file=sys.stderr)
        return 2

    import web_dialogs
    web_dialogs.desktop_file_window(os.environ, sys.platform)
    # Isolate BEFORE anything reads a path. --live opts out and runs on the real store.
    live = Path(app.resolve_data_dir())
    if "--live" in argv:
        app.DATA_DIR = live
        app.SETTINGS_FILE = live / "deskpilot_settings.json"
        app.CHATS_FILE = live / "deskpilot_chats.json"
        app.GEN_DIR = live / "generated_images"
    else:
        prof = _web_profile(live)
        # These four are the ONLY assignable path globals (verified against the module:
        # there is no SYSTEM_PROMPT_FILE and no BACKUP_DIR - my first attempt assigned
        # both, which created dead names and would have left the web build reading the
        # LIVE SYSTEMPROMPT.md while looking isolated). Everything else derives:
        #   _backup_dir()        -> CHATS_FILE's directory
        #   system_prompt_file() -> DATA_DIR
        app.DATA_DIR = prof
        app.SETTINGS_FILE = prof / "deskpilot_settings.json"
        app.CHATS_FILE = prof / "deskpilot_chats.json"
        app.GEN_DIR = prof / "generated_images"
        # Reset the prompt-path cache by CLEARING it, not by assigning None. The module
        # declares _SP_FILE_CACHE as a dict and reads .get("base") on the first request,
        # so assigning None made every send die with "'NoneType' object has no attribute
        # 'get'" - and because the failure is caught and rendered as a transcript error
        # line, the app looked alive while being completely unable to answer.
        try:
            app._SP_FILE_CACHE.clear()
            app._SP_CACHE.clear()
        except Exception:
            pass
        # SEED the prompt, do not mirror it. The copy used to be unconditional, which was
        # fine while the web profile was a scratch copy and fatal at cutover: `live` is
        # %LOCALAPPDATA%\Deskpilot, so as soon as the web app became primary, every launch
        # overwrote the prompt the user had just edited with the retired Tk profile's stale
        # one. Same first-run-only rule as the settings/chats seeding above.
        src_prompt = live / app.SYSTEMPROMPT_NAME
        dst_prompt = prof / app.SYSTEMPROMPT_NAME
        if src_prompt.exists() and (not dst_prompt.exists()
                                    or dst_prompt.stat().st_size == 0):
            try:
                import shutil
                shutil.copy2(src_prompt, dst_prompt)
            except Exception as e:
                print("[web] prompt copy failed: %s" % e)
        print("[web] data dir: %s   (live store untouched; pass --live to override)"
              % prof)

    # The single-instance lock is taken by app.main(), which this path does not go
    # through. Without it, two web windows on one profile can both save the chat store -
    # and that is precisely how the 2026-10-30 loss happened, so it is not optional.
    try:
        mine = app._acquire_instance_lock(Path(app.CHATS_FILE).parent)
    except Exception as e:
        print("[web] instance lock unavailable (%s) - continuing" % e)
        mine = True
    if not mine:
        folder = Path(app.CHATS_FILE).parent
        try:
            pid = int((folder / app.LOCK_FILE_NAME).read_text("utf-8"))
        except (OSError, ValueError):
            pid = -1                           # any program may take the front
        text = one_window.words(one_window.ask(folder, pid))
        if text:
            one_window.tell(text)
        return 3

    from conversation_store import Store
    runtime.configure(Path(app.CHATS_FILE).parent)
    runtime.event("desktop.start")
    app.use_project_folder(Path(app.CHATS_FILE).parent)
    app._store = Store(app.CHATS_FILE, app._atomic_write)
    try:
        w = WebApp()
    except Exception as exc:
        runtime.event("desktop.start_failed",exc)
        message = ("DeskPilot could not start. Check the free disk space, the history files and the logs in " +
                   str(Path(app.CHATS_FILE).parent) + " before retrying. " + type(exc).__name__)
        print(message, file=sys.stderr)
        try:
            app.messagebox.showerror("DeskPilot startup", message)
        except Exception:
            pass
        return 1
    runtime.event("desktop.ready", ms=int((time.monotonic()-runtime.started)*1000))
    api = Api(w)
    if not UI_HTML.exists():
        print("missing %s" % UI_HTML, file=sys.stderr)
        return 2
    html = UI_HTML.read_text(encoding="utf-8")

    # window_geometry is stored in DEVICE pixels (the Tk build wrote it). pywebview
    # takes LOGICAL pixels and multiplies by the scale itself, so convert here or every
    # Tk<->web flip resizes the window by the DPI factor. See SOW 5d.
    try:
        import ctypes
        scale = ctypes.windll.user32.GetDpiForSystem() / 96.0 or 1.0
    except Exception:
        scale = 1.0
    width, height, left, top = _split_geometry(
        str(w.settings.get("window_geometry") or ""))
    left, top = _on_a_screen(width, left, top)
    requested_device = (width, height, left, top)
    win = webview.create_window(
        "%s v%s" % (app.APP_NAME, getattr(app, "VERSION_DISPLAY", app.VERSION)),
        html=html, js_api=api,
        width=int(width / scale), height=int(height / scale),
        x=int(left / scale), y=int(top / scale),
        min_size=(760, 480), text_select=True)
    w._win = win

    def project_drop(event):
        files = event.get("dataTransfer", {}).get("files", [])
        path = files[0].get("pywebviewFullPath") if len(files) == 1 else None
        folder = path if path and Path(path).is_dir() else ""
        win.evaluate_js("window.projectDrop(" + json.dumps(folder) + ")")

    def project_listener(*_):
        try:
            win.dom.get_element("#projectDrop").on("drop", project_drop)
        except Exception as exc:
            print("Project drop unavailable, use Browse:", exc)
    win.events.loaded += project_listener

    drift, seen = [0, 0], set()                # pywebview skips a handler when the one before it removes itself

    def on_loaded(*_a):
        if "loaded" in seen:
            return
        seen.add("loaded")
        # Qt reports the position WITHOUT the title bar but places the window WITH it, so each launch
        # would move it down by one title bar. Off Windows: what it reports now minus what was asked.
        try:
            drift[:] = [int(win.x) - int(left / scale), int(win.y) - int(top / scale)]
        except Exception:
            drift[:] = [0, 0]

    def on_first_shown(*_a):
        if "shown" in seen:
            return
        seen.add("shown")
        threading.Thread(target=one_window.listen, daemon=True, name="dp-second-start", args=(
            Path(app.CHATS_FILE).parent, lambda token: one_window.bring_forward(win, token), w._pump_stop)).start()
    win.events.shown += on_first_shown

    if os.name != "nt":
        try:
            win.events.loaded += on_loaded
        except Exception:
            pass

    def on_closing():
        if getattr(w, "_closed", False):
            return
        if w._wait_for_settings():
            return False
        remember_geometry(w, win, scale, requested_device, drift)
        api._popouts_close()        # Batch G: agent pop-outs close with the main window
        w.on_close()

    w._finish_settings_exit = on_closing
    try:
        win.events.closing += on_closing
    except Exception:
        pass

    # --autoexit N: close by itself. Used by the launch probe so a crash THERE cannot
    # leave a GUI process running on the owner's machine, holding the instance lock and
    # competing for the single-slot inference engine.
    if "--autoexit" in argv:
        try:
            secs = float(argv[argv.index("--autoexit") + 1])
        except Exception:
            secs = 30.0

        def _auto():
            time.sleep(secs)
            try:
                w.on_close()
            except Exception:
                os._exit(0)
        threading.Thread(target=_auto, daemon=True, name="dp-autoexit").start()
        print("[web] auto-exit armed for %.0fs" % secs)

    # debug=True opens DevTools, which is how the first visual pass gets checked.
    # Load only the SDK after the window is shown. No network traffic or credentials.
    def warm_client_library(*_args):
        threading.Thread(target=app._openai_class, daemon=True, name="dp-sdk-warmup").start()
    win.events.shown += warm_client_library
    clear_drops(w._recovery.files if hasattr(w, "_recovery") else {})
    webview.start(debug="--debug" in argv, storage_path=str(temp_files.folder()/"window"), **linux_start())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
