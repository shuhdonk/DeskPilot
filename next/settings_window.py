"""DeskPilot Next — Settings bridge (WebView2 window over the REAL settings store).

Design
------
* Runs as a CHILD PROCESS (`--settings-window`), not a thread. pywebview owns the
  main thread, so it cannot coexist with Tk's; and a child process means the UI
  needs no HTTP port and no auth token.
* It reuses the REAL save path (`save_settings` -> `_atomic_write`), so the rolling
  .bak, the fsync-before-swap rule and the File Workspace sync all behave exactly
  as they do in the Tk app. Nothing about persistence is reimplemented here.
* Validation is INLINE (per-field errors returned to the UI), never a modal. That
  was the main complaint about the old dialog.

Data dir: uses the SAME resolution as the app (resolve_data_dir), but with
APP_NAME "DeskpilotNext" so the Next build and the installed app can run
side by side without sharing an instance lock or a settings file.
"""

from __future__ import annotations

import json
import hashlib
import tempfile
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

# ── make the stable app importable, but DO NOT run its main() ───────────────
_HERE = Path(__file__).resolve().parent
_APP_DIR = _HERE.parent                      # deskpilot_data/
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))



def _app_module():
    """The running app as a module. Never re-runs its main().

    Source form: deskpilot.py sits in _APP_DIR and imports as a normal module.
    Frozen form: the entry script is loaded as __main__ and there is no module
    named "deskpilot" in the PYZ, so fall back to sys.modules. Verified both ways
    against a real onedir build (the entry module also imports by its own name).
    """
    try:
        import deskpilot as m
        return m
    except ImportError:
        main_mod = sys.modules.get("__main__")
        if main_mod is not None and hasattr(main_mod, "DEFAULT_SETTINGS"):
            return main_mod
        raise


app = _app_module()

from settings_schema import (                # noqa: E402
    SECTIONS, build_payload, apply_values, coerce, SAMPLING_SECTION,
)

NEXT_APP_NAME = "DeskpilotNext"
DEFAULT_SETTINGS_FILE = _APP_DIR / "deskpilot_settings.json"
GEOMETRY_NAME = "settings_window_geometry.json"


def next_data_dir() -> Path:
    """A writable dir for the NEXT build, separate from the stable one."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / NEXT_APP_NAME
    return _APP_DIR / NEXT_APP_NAME


def live_data_dir() -> Path:
    """The STABLE app's live data dir (same resolution the app uses)."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Deskpilot"
    return _APP_DIR


def read_path() -> Path:
    """Where to READ current values from. The live store is authoritative."""
    nd = next_data_dir() / "deskpilot_settings.json"
    if nd.exists():
        return nd
    live = live_data_dir() / "deskpilot_settings.json"
    if live.exists():
        return live
    snapshot = _APP_DIR / "deskpilot_settings.json"
    if snapshot.exists():
        return snapshot
    return nd


def write_path() -> Path:
    """Where to WRITE. Always the Next store.

    ⚠ Read and write are deliberately DIFFERENT paths. The first version returned
    one path for both, which meant opening the window (reading the live store)
    and then saving would have rewritten the STABLE app's settings file - the
    exact thing the side-by-side requirement forbids.
    """
    nd = next_data_dir()
    nd.mkdir(parents=True, exist_ok=True)
    return nd / "deskpilot_settings.json"


def load_settings(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return app._carry_reviewers(data)
    except Exception:
        pass
    return dict(getattr(app, "DEFAULT_SETTINGS", {}))


# ── geometry (remembered across opens) ──────────────────────────────────────
def geometry_path(base: Optional[Path] = None) -> Path:
    """Where the remembered size/position lives - beside the store in use.

    Takes the base dir rather than always using the Next profile: in the shipped
    app the window must remember its geometry in the app's own data dir, and the
    two builds must not fight over one file.
    """
    return (base or next_data_dir()) / GEOMETRY_NAME


def load_geometry(base: Optional[Path] = None) -> Dict[str, int]:
    """Last window position/size, or {} when absent/corrupt. Never raises."""
    try:
        data = json.loads(geometry_path(base).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {k: int(data[k]) for k in ("x", "y", "width", "height")
                    if isinstance(data.get(k), (int, float))}
    except Exception:
        pass
    return {}


def save_geometry(geo: Dict[str, int], base: Optional[Path] = None) -> None:
    try:
        # base must be threaded through: writing to the Next profile while reading
        # from the app's own store means the remembered position never applies.
        path = geometry_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(geo, indent=2), encoding="utf-8")
    except Exception:
        pass


# ── releasing the always-on-top pin ──────────────────────────────────────────
# Kept at module level and dependency-free so it can be tested with no window.
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010


def find_own_window(title: str) -> int:
    """HWND of a visible window with this exact title belonging to OUR process.

    Zero when there is none. The pid filter is not paranoia: without it a stray
    "DeskPilot Settings" window in another program would be the one we restyle.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPVOID, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.restype = wintypes.BOOL

    me = ctypes.windll.kernel32.GetCurrentProcessId()
    found = {"hwnd": 0}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        if found["hwnd"]:
            return False                      # stop enumerating
        if not user32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if buf.value != title:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != me:
            return True                       # someone else's window - never ours
        found["hwnd"] = hwnd
        return False

    user32.EnumWindows(cb, 0)
    return int(found["hwnd"] or 0)


def is_topmost(hwnd: int) -> bool:
    """WS_EX_TOPMOST on this HWND. False on any failure - never raises."""
    if not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        return bool(user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOPMOST)
    except Exception:
        return False


def unpin_topmost(title: str, attempts: int = 30, delay: float = 0.1) -> bool:
    """Clear WS_EX_TOPMOST on our own window. True if it is unpinned afterwards.

    Safe from any thread: SetWindowPos is a Win32 call the OS marshals to the
    owning thread, unlike win.on_top which writes a WinForms property directly and
    must stay on the UI thread. That distinction is the whole reason the first
    attempt at this crashed the window.

    Retries because the caller runs as soon as the window is shown and the form may
    still be finishing construction; gives up quietly, since a window that stays
    pinned is the pre-existing annoyance, not a new failure.
    """
    import ctypes
    import time
    from ctypes import wintypes

    for _ in range(max(1, attempts)):
        hwnd = find_own_window(title)
        if hwnd:
            try:
                user32 = ctypes.windll.user32
                user32.SetWindowPos.restype = wintypes.BOOL
                user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                                ctypes.c_int, ctypes.c_int,
                                                ctypes.c_int, ctypes.c_int,
                                                ctypes.c_uint]
                user32.SetWindowPos(hwnd, ctypes.c_void_p(_HWND_NOTOPMOST), 0, 0, 0, 0,
                                    _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
            except Exception:
                return False
            if not is_topmost(hwnd):
                return True
        time.sleep(delay)
    return False


def use_next_profile() -> Path:
    """Point the app's PROMPT-FILE resolution at the Next profile.

    ⚠ This existed because the child had no profile at all. app.DATA_DIR is set
    only by app.main(), which the settings child deliberately never calls, so
    system_prompt_file() fell through to resolve_data_dir() with APP_NAME still
    "Deskpilot" and returned the LIVE app's SYSTEMPROMPT.md. The window would have
    read and written the stable app's prompt - the exact side-by-side violation the
    read/write split in write_path() was built to prevent. DATA_DIR has exactly one
    reader (system_prompt_file), so this is the whole blast radius.

    Seeds the prompt file from the live store when absent, with the launcher's
    rule: copy, never move.
    """
    nd = next_data_dir()
    nd.mkdir(parents=True, exist_ok=True)
    app.APP_NAME = NEXT_APP_NAME
    app.DATA_DIR = nd
    mine = nd / getattr(app, "SYSTEMPROMPT_NAME", "SYSTEMPROMPT.md")
    if not mine.exists():
        live = live_data_dir() / getattr(app, "SYSTEMPROMPT_NAME", "SYSTEMPROMPT.md")
        if live.exists():
            try:
                mine.write_bytes(live.read_bytes())
            except Exception:
                pass
    return nd


def _fresh(api: Any) -> None:
    """Adopt what is on disk NOW, before changing anything. v1.2.156.

    Every save writes the whole file, and the main window writes it too. Without this the window
    wrote back the copy it read when it OPENED, so a tool switched to Off in the main window
    meanwhile came back on. A missing file (a first run) keeps the copy in memory."""
    path = getattr(api, "_path", None)
    if path is None:
        return
    for _ in range(5):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception:
            time.sleep(0.03)            # being replaced by the app at this very moment
            continue
        if isinstance(data, dict) and data:
            api._settings = app._carry_reviewers(data)
        return


def _origin(url: Any) -> Tuple[str, str, int]:
    """(scheme, host, port): what a saved API key belongs to."""
    try:
        u = urlsplit(str(url or "").strip())
        return (u.scheme.lower(), (u.hostname or "").lower(),
                u.port or (443 if u.scheme.lower() == "https" else 80))
    except ValueError:
        return ("", str(url or ""), 0)


def _pick_key(typed: Any, clear: Any, old_key: Any, old_url: Any, url: Any) -> Tuple[str, str]:
    """(key, error). Blank keeps the saved key, but only for the server it was saved for."""
    typed, old_key = str(typed or "").strip(), str(old_key or "").strip()
    if typed:
        return typed, ""
    if clear or not old_key:
        return "", ""
    if _origin(old_url) != _origin(url):
        return "", ("The server address changed. Enter the key for the new server, or tick "
                    "Remove key.")
    return old_key, ""


def _url_error(url: str) -> str:
    if not url:
        return "Enter the server address."
    if not url.lower().startswith(("http://", "https://")):
        return "Must start with http:// or https://"
    return "" if _origin(url)[1] else "That address has no server name in it."


from web_dialogs import EditClipboard, with_edit_menu


REVIEWERS = ("reviewer_1", "reviewer_2", "reviewer_3", "reviewer_backup")


class Api(EditClipboard):
    """The JS-facing surface. Every method is synchronous and returns plain data."""

    def __init__(self, window, settings: Dict[str, Any], path: Path):
        self._win = window
        self._settings = settings
        self._path = path
        self._lock = threading.Lock()
        # Raw entries from the last /models reply, for Save-time name resolution.
        # Empty until a refresh runs, and normalization is skipped while empty -
        # better to save what was typed than to guess without evidence.
        self._model_entries: List[dict] = []
        # v1.2.156: what the page has typed but not saved, for the window's X button.
        self._owner_request = None
        self._unsaved = False
        self._closing_ok = False
        self._ask_unanswered = False
        # default_workspace_root() reads this module global. Without the sync, a
        # File Workspace set in the store would be ignored and skills would be
        # installed into the script folder instead of the user's workspace.
        app._sync_active_file_workspace(self._settings)

    # ── persistence (one path: the real save_settings/_atomic_write) ────────
    def _persist(self) -> bool:
        """Write self._settings through the real path, restoring the global after."""
        old_settings_file = app.SETTINGS_FILE
        try:
            app.SETTINGS_FILE = self._path
            self._path.parent.mkdir(parents=True, exist_ok=True)
            ok = bool(app.save_settings(self._settings))
        except Exception:
            return False
        finally:
            app.SETTINGS_FILE = old_settings_file
        if ok:
            self._touch_sentinel()
        return ok

    def _touch_sentinel(self) -> None:
        """Tell the parent process 'the store just changed', so it can re-read it.

        There is no channel between the two processes - stdout is a log file and the
        pywebview bridge is in-process to the child only - so the signal is a file
        beside the store whose mtime the parent polls. Best-effort: if it cannot be
        written the app still works, it just refreshes on window close as before.
        """
        try:
            name = getattr(app, "SETTINGS_SENTINEL_NAME", "settings_window.saved")
            Path(self._path).with_name(name).write_text(
                "saved\n", encoding="utf-8")
        except Exception:
            pass

    # ── save ────────────────────────────────────────────────────────────────
    def save(self, values: Dict[str, Any]) -> Dict[str, Any]:
        """Write the given keys and nothing else. The page sends only what changed."""
        values = values or {}
        with self._lock:
            _fresh(self)
            base = dict(self._settings)
            if isinstance(base.get(SAMPLING_SECTION), dict):
                base[SAMPLING_SECTION] = dict(base[SAMPLING_SECTION])   # a refused save leaves no trace
            updated, errors = apply_values(base, values)
            if errors:
                return {"ok": False, "errors": errors}
            # H6: a refused agent folder is refused HERE, inline under its field - the app
            # would otherwise fall back silently to the default and the owner would not know
            try:
                rep = app.agent_folder_report(updated)
            except Exception:
                rep = {}
            # Only when a folder is being saved: an old bad folder must not block a switch that
            # has nothing to do with it.
            ferr = {k: r["error"] for k, r in (rep or {}).items()
                    if isinstance(r, dict) and r.get("error")
                    and {"agents_dir", "deskpilot_source_dir", "file_workspace"} & set(values)}
            if ferr:
                return {"ok": False, "errors": ferr}
            notes = (self._normalize_models(updated)
                     if {"model_name", "expert_model"} & set(values) else [])

            self._settings = updated
            if not self._persist():
                return {"ok": False, "errors": {"_": f"Could not write {self._path}"}}
            app._sync_active_file_workspace(self._settings)
            try:
                # H6: same order as load_settings - the source first, the Agents folder is
                # checked against it; this also makes the 9 team folders
                app.sync_deskpilot_source(self._settings)
                app.sync_agents_dir(self._settings)
            except Exception:
                pass
            # Echo back what was actually stored, not what was typed: normalisation
            # may have rewritten the model name, and the form must show the truth.
            # Only keys that are really present - the UI spreads this over its own
            # state, so a null here would BLANK a field that was never touched.
            echo = {k: updated[k] for k in ("model_name", "model_history",
                                            "expert_model", "expert_model_history")
                    if k in updated}
            # the stored form of what was sent: a list comes back de-duplicated, a blank number 0
            stored = build_payload(updated)["values"]
            echo.update({k: stored[k] for k in values if k in stored})
            return {"ok": True, "errors": {}, "notes": notes, "values": echo}

    def _normalize_models(self, updated: Dict[str, Any]) -> List[str]:
        """Resolve the typed model names to exact server IDs, and keep the history.

        Ported from the Tk dialog's Save handler, which did this inline. Two things
        ride on it:
          * a display name, or an id missing its namespace prefix, would otherwise
            save fine and then 404 at CHAT time - far from where it was typed;
          * model_history / expert_model_history are what the dropdown offers when
            the server is down, and nothing else writes them.
        Returns human-readable notes for the status line.
        """
        notes: List[str] = []
        cap = getattr(app, "MODEL_HISTORY_MAX", 20)

        name = str(updated.get("model_name") or "").strip()
        if name and self._model_entries:
            try:
                canon, status = app.normalize_model_name(name, self._model_entries)
            except Exception:
                canon, status = name, "error"
            if status == "resolved" and canon != name:
                notes.append(f"Model Name corrected to the server ID: {canon}")
                name = canon
            elif status == "ambiguous":
                notes.append("Model Name matches several server models - used as typed")
            updated["model_name"] = name
        if name:
            hist = [h for h in (updated.get("model_history") or [])
                    if isinstance(h, str) and h != name]
            hist.insert(0, name)
            updated["model_history"] = hist[:cap]

        exp = str(updated.get("expert_model") or "").strip()
        if exp:
            eh = [h for h in (updated.get("expert_model_history") or [])
                  if isinstance(h, str) and h != exp]
            eh.insert(0, exp)
            updated["expert_model_history"] = eh[:cap]
        return notes

    # ── model lists ──────────────────────────────────────────────────────
    def refresh_models(self, url: str, key: str) -> Dict[str, Any]:
        """GET {url}/models for the PRIMARY server.

        Returns the ids to offer, which ones the server reports as LOADED (the exact
        strings a chat request must use), and a note explaining the situation. The
        raw entries are cached so Save can normalize a typed name against them.
        """
        if not (url or "").strip():
            return {"ok": False, "message": "Set the Server URL first."}
        why: Dict[str, Any] = {}
        try:
            info = app.fetch_model_info(url or "", key or "", timeout=8, errors=why)
        except Exception as e:
            self._model_entries = []
            return {"ok": False, "message": f"Failed: {e}", "ids": [], "loaded": []}
        self._model_entries = info or []
        ids = [str(m.get("id")).strip() for m in self._model_entries if m.get("id")]
        try:
            rows = app.model_browser_rows(self._model_entries)
        except Exception:
            rows = []
        try:
            loaded = list(app.loaded_model_ids(self._model_entries))
        except Exception:
            loaded = []
        if loaded:
            note = "Loaded on server (use these exact IDs): " + ", ".join(loaded)
        elif ids:
            # A proxy-style server (OpenRouter and friends) lists every model it can
            # route to and states no residency. "Pick one to load" is wrong advice for
            # those - nothing is loaded there, and the ID still has to be exact. The
            # browser is the way to choose: the ID is long, namespaced and typed wrong
            # far more often than not.
            note = (f"Server lists {len(ids)} model(s) and reports none as loaded - it "
                    "routes to models it does not host. Use Browse to pick one.")
        else:
            # The list came back empty. Before this, that was a dead end: a wrong URL,
            # a dead server, a rejected key and a server that simply has no /models all
            # looked identical. fetch_model_info now says which, so say it here.
            note = "No model list from the server" + (
                ": " + str(why.get("reason")) if why.get("reason") else
                " - saved history shown below.")
            if why.get("detail"):
                note += " | " + str(why["detail"])[:160]
        return {"ok": bool(ids), "ids": ids, "loaded": loaded, "rows": rows,
                "note": note[:400],
                "message": (f"Model list updated: {len(ids)} model(s) from server"
                            if ids else
                            "Model list unavailable: " + str(why.get("reason")
                                                             or "no /models response"))}

    def refresh_expert_models(self, url: str, key: str) -> Dict[str, Any]:
        """GET {url}/models for the CONSULTANT endpoint - its own URL and key.

        The expert list is fetched from the expert endpoint because guessing an ID
        produced a name that is not in Google's list at all. Gemini returns
        "models/<name>" while its own chat examples use the bare "<name>"; offer the
        bare form, since _tool_ask_expert retries the other form if the endpoint
        disagrees.
        """
        if not (url or "").strip() or not (key or "").strip():
            return {"ok": False,
                    "message": "Set Consultant URL and key first.", "ids": []}
        why: Dict[str, Any] = {}
        try:
            info = app.fetch_model_info(url, key, timeout=20, errors=why)
        except Exception as e:
            return {"ok": False, "message": f"Failed: {e}", "ids": []}
        ids: List[str] = []
        loaded: List[str] = []
        for m in info or []:
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            bare = mid[7:] if mid.startswith("models/") else mid
            if bare not in ids:
                ids.append(bare)
            # v1.2.131: this used to always return loaded=[], so "Use loaded model" could
            # never appear for the CONSULTANT field - and a one-model server then looked
            # like an empty box with no way to discover its name. llama.cpp / llama-swap /
            # LM Studio report status:{value:"loaded"}; honour it.
            st = m.get("status")
            stv = str(st.get("value") if isinstance(st, dict) else (st or "")).lower()
            if stv == "loaded" and bare not in loaded:
                loaded.append(bare)
        if not ids and why.get("reason"):
            return {"ok": False, "message": "Model list unavailable: "
                                             + str(why["reason"]), "ids": []}
        if ids:
            pro = [i for i in ids if "pro" in i.lower()]
            msg = f"{len(ids)} models from the expert endpoint"
            if pro:
                msg += " - Pro: " + ", ".join(pro[:4])
        else:
            msg = ("No model list from that endpoint (check the URL/key) - "
                   "type the ID.")
        return {"ok": bool(ids), "ids": ids, "loaded": loaded, "note": msg[:200],
                "message": msg}

    def verify_sampling(self, values: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Settings -> Models -> Advanced -> Verify parameters, ported from the Tk dialog.

        `values` is the live form, and it is REQUIRED for the probe to mean anything. Called
        with no arguments it read self._settings - the dictionary loaded when the window
        opened - so editing repetition_penalty to 1.15 and clicking Verify parameters tested
        the OLD value and reported on it as though it were the one on screen. The whole point
        of the button is to test a parameter before committing to it. test_connection already
        took its fields as arguments for exactly this reason; this one had been left behind.

        Merged through apply_values onto a COPY, so an unsaved edit can never reach disk and
        an invalid field cannot poison the session's working settings. Fields the form has not
        touched keep their saved values, because the UI sends the whole form anyway.

        Asks the server, with a handful of bounded probe requests, whether it accepts
        each configured sampling key and whether the output behaves as though the
        settings were live - so a parameter the server silently ignores cannot
        masquerade as applied. Evidence only; it never writes a setting.

        Uses a PRIVATE client (timeout + max_retries=0), never the pooled chat client,
        so it cannot perturb the turn path. Synchronous like skills_install: pywebview's
        bridge is request/response, so the UI disables the button and waits.

        ⚠ ONE BEHAVIOUR THE TK DIALOG HAD AND THIS CANNOT: it refused to run while a
        chat turn was in flight, because two concurrent request streams make the
        verdict meaningless. The settings child has no channel to the parent's _busy
        flag (stdout is a log file; the bridge is in-process to the child). The probe
        remains SAFE mid-turn - private client, no shared state - so it is offered with
        the caveat stated in the result rather than silently dropped. Silently dropping
        a behaviour is the exact bug class that lost the model list in 1.2.32.
        """
        with self._lock:
            _fresh(self)
            probe_settings = dict(self._settings)
            if isinstance(probe_settings.get(SAMPLING_SECTION), dict):
                probe_settings[SAMPLING_SECTION] = dict(probe_settings[SAMPLING_SECTION])
        if values:
            # Errors are deliberately ignored here: an invalid field shows its own inline
            # message, and refusing to probe because some unrelated field is mid-edit would
            # be worse than probing with that one field left at its saved value.
            probe_settings, _errs = apply_values(probe_settings, dict(values))

        model = str(probe_settings.get("model_name") or "").strip()
        if not model:
            return {"ok": False, "lines": ["REFUSED: Model Name is empty - set it first."],
                    "status": "Verification refused: no model name"}
        cls = app._openai_class()
        if cls is None:
            return {"ok": False,
                    "lines": ["REFUSED: the 'openai' package is not installed."],
                    "status": "Verification refused: openai not installed"}
        url = str(probe_settings.get("server_url") or "").strip()
        key = str(probe_settings.get("api_key") or "").strip() or "sk-local"
        try:
            if app.plan.is_plan(url):
                return {"ok": False, "lines": ["Sampling probes are unavailable on the ChatGPT plan."],
                        "status": "ChatGPT uses provider defaults"}
            client = cls(base_url=url or None, api_key=key,
                         timeout=app.VERIFY_TIMEOUT, max_retries=0)
        except Exception as e:
            return {"ok": False,
                    "lines": ["REFUSED: could not create an API client "
                              "(check Server URL / API Key).", str(e)],
                    "status": "Verification failed: no API client"}

        lines: List[str] = []
        try:
            info = app.fetch_model_info(url, key) if url else []
            kwargs = app.sampling_kwargs(probe_settings)
            app.run_sampling_verify(
                client, model, kwargs["top"], kwargs["flat"], info,
                timeout=app.VERIFY_TIMEOUT,
                report=lambda group: lines.extend(str(x) for x in group))
            lines.append("(evidence only: a server can accept a key and ignore it)")
            lines.append("")
            lines.append("NOTE: unlike the classic dialog this cannot tell whether a "
                         "chat turn is running; if one is, read the verdict as "
                         "indicative rather than conclusive.")
            return {"ok": True, "lines": lines,
                    "status": "Sampling verification finished"}
        except Exception as e:
            # str(e) is often EMPTY (TypeError/KeyError with no args), which rendered
            # as "Verification aborted: " and told the user nothing. The type name is
            # the informative part when the message is not.
            detail = f"{type(e).__name__}: {e}".strip()
            return {"ok": False, "lines": lines + ["Verification aborted: " + detail],
                    "status": "Sampling verification aborted"}

    # ── skills ─────────────────────────────────────────────────────────────
    def skills_list(self) -> Dict[str, Any]:
        """Installed skills (all of them) with their enabled flag."""
        try:
            found = app._discover_skills(self._settings)
        except Exception as e:
            return {"ok": False, "message": f"Scan failed: {e}", "skills": []}
        enabled = {n.strip().lower() for n in app._enabled_skill_names(self._settings)}
        rows = [{
            "name": s.get("name", ""),
            "description": s.get("description", ""),
            "dir": str(s.get("dir", "")),
            "platforms": s.get("platforms", ""),
            "supported": bool(s.get("supported_here", True)),
            "enabled": str(s.get("name", "")).strip().lower() in enabled,
        } for s in found]
        return {"ok": True, "skills": rows,
                "folders": [str(p) for p in app._skill_dirs(self._settings)]}

    def skills_catalog(self, live: bool = False) -> Dict[str, Any]:
        """The offline bundled catalog, or the live GitHub one when asked."""
        records = None
        if live:
            records = app._refresh_catalog_from_github()
        if not records:
            records = app._catalog_records()
        rows = [{
            "name": r.get("name", ""),
            "description": r.get("description", ""),
            "category": r.get("category", ""),
            "folder": app._skill_folder_key(r),
        } for r in records]
        return {"ok": True, "records": rows, "live": bool(live and records)}

    # ── connections (v1.2.156: one list, one click) ──────────────────────
    # The page never receives a saved key, only whether there is one. Everything that needs a key
    # (switching, testing, listing models) happens here.
    @staticmethod
    def _conn_row(src: Dict[str, Any]) -> Dict[str, Any]:
        """The six connection values, cleaned, so two rows can be compared."""
        out: Dict[str, Any] = {}
        for k in app.PROFILE_KEYS:
            if k in app.PROFILE_BLANKS:
                out[k] = Api._ctx_int(src.get(k))
            else:
                out[k] = str(src.get(k) or "").strip()
        return out

    @staticmethod
    def _conn_public(row: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: v for k, v in row.items() if k != "api_key"}
        out["has_key"] = bool(row.get("api_key"))
        return out

    def _active_name(self) -> Tuple[str, bool]:
        """(the saved connection in use, whether every detail matches). ("", False) = not saved."""
        cur = Api._conn_row(self._settings)
        near = ""
        for p in app._profiles(self._settings):
            row = Api._conn_row(p)
            if row == cur:
                return p["name"], True
            if not near and row["server_url"] == cur["server_url"] \
                    and row["model_name"] == cur["model_name"]:
                near = p["name"]
        return near, False

    def _consultant_row(self) -> Dict[str, str]:
        s = self._settings
        return {"server_url": str(s.get("expert_server_url") or "").strip(),
                "api_key": str(s.get("expert_api_key") or "").strip(),
                "model": str(s.get("expert_model") or "").strip()}

    @staticmethod
    def _consultant_from(row: Dict[str, Any]) -> Dict[str, str]:
        # the consultant needs SOME key to count as set up; a local server accepts any
        return {"server_url": row["server_url"], "api_key": row["api_key"] or "sk-local",
                "model": row["model_name"]}

    def chatgpt_plan(self, action: str, account: str = "", model: str = "") -> dict:
        """Run plan actions on the settings bridge, never return a credential."""
        pl = app.plan
        if action not in ("save", "agent"):
            return pl.settings_action(action, account)
        info = pl.settings_action("status", account)
        row = next((a for a in info.get("accounts", []) if a["id"] == account), None)
        if not row or not row["confirmed"] or not row["allowed"]:
            return {"ok": False, "message": "Enable ChatGPT plan in Settings > Models first."}
        url = pl.PLAN + account
        try:
            pl._access(url, model)
        except Exception:
            return {"ok": False, "message": "Refresh your ChatGPT models and check plan access."}
        name = ("ChatGPT " + model[:32] + " " + account[:6])
        if action == "agent":
            return self.endpoint_add(name.replace(" ", "-"), url, "", model)
        with self._lock:
            _fresh(self)
            rows = app._profiles(self._settings)
            match = next((r for r in rows if r["server_url"] == url and r["model_name"] == model), None)
            if match:
                return dict(self._connections(), name=match["name"], message="Already saved")
        return self.connection_save("", dict(name=name, server_url=url, model_name=model), True)

    def connections_list(self) -> Dict[str, Any]:
        with self._lock:
            _fresh(self)
            return self._connections()

    def _connections(self) -> Dict[str, Any]:
        name, exact = self._active_name()
        rows = [dict(Api._conn_public(Api._conn_row(p)), name=p["name"], kind=p["kind"],
                     active=p["name"] == name) for p in app._profiles(self._settings)]
        cur = Api._conn_row(self._settings)
        con = self._consultant_row()
        mode = "off"
        if app.consultant_ready(self._settings):
            selected = app.consultant_connection(self._settings)
            mode = 'use:' + selected if selected else 'custom'
        default = all(cur[k] == Api._conn_row(app.DEFAULT_SETTINGS)[k]
                      for k in ("server_url", "model_name", "api_key"))
        return {"ok": True, "connections": rows, "max": app.CONNECTION_PROFILES_MAX,
                "current": dict(Api._conn_public(cur), saved_as=name, exact=exact,
                                untouched=default),
                "consultant_parameters": {slot:app.consultant_controls(self._settings,ep)
                    for slot in ('consultant','consultant2') if (ep:=app.consultant_slot(self._settings,slot))},
                "consultant2": self._settings.get("consultant2_profile",""),
                "reviewers": {k: self._settings.get(k, app.DEFAULT_SETTINGS[k]) for k in REVIEWERS},
                "consultant": {"mode": mode, "server_url": con["server_url"],
                               "model": con["model"],
                               "has_key": con["api_key"] not in ("", "sk-local")},
                "warnings": (app.restrictive_router_samplers(self._settings)
                             if app.is_router_url(cur["server_url"]) else [])}

    def _adopt(self, row: Dict[str, Any]) -> None:
        """Make `row` the connection in use (in memory; the caller persists)."""
        for k in app.PROFILE_KEYS:
            self._settings[k] = row[k]
        self._model_entries = []            # they described the previous server
        self._normalize_models(self._settings)

    def _done(self, message: str = "", **extra: Any) -> Dict[str, Any]:
        if not self._persist():
            _fresh(self)                    # what did not reach the disk is not true
            return {"ok": False, "message": "Could not write the settings file."}
        return dict(self._connections(), message=message, **extra)

    def connection_use(self, name: str) -> Dict[str, Any]:
        """Switch to a saved connection: every value, blanks included, saved at once."""
        with self._lock:
            _fresh(self)
            vals = app.profile_apply(self._settings, name)
            if not vals:
                return {"ok": False, "message": "That connection is no longer in the list."}
            row = Api._conn_row(vals)
            if _url_error(row["server_url"]) or not row["model_name"]:
                return {"ok": False, "edit": True,
                        "message": "Fill in its server and model first."}
            self._adopt(row)
            return self._done("Now using %s" % name)

    def _consultant_identity(self, old, new):
        # Preserve a connection's initial identity even when it is not
        # selected. Reserve a fresh identity for reuse of a vacated name.
        # Freeze legacy resolution before changing the set of matches.
        if 'expert_connection' not in self._settings and self._settings.get('expert_model'):
            self._settings['expert_connection'] = app.consultant_connection(self._settings)
        if old == new:
            return
        import uuid
        ids = dict(self._settings.get('consultant_connection_ids') or {})
        if old:
            ids[new] = ids.get(old, old)
            ids[old] = uuid.uuid4().hex + uuid.uuid4().hex
            for key in ('expert_connection','consultant2_profile'):
                if self._settings.get(key) == old:
                    self._settings[key] = new
        self._settings['consultant_connection_ids'] = ids

    def _consultant_model(self, name, row, *, remember='', reset=False):
        # A main-only switch must not become a consultant switch on reselect.
        stable = (self._settings.get('consultant_connection_ids') or {}).get(name,name)
        models = dict(self._settings.get('consultant_model_pins') or {})
        if reset or remember:
            if reset:
                models.pop(stable,None)
            else:
                models[stable] = remember
            self._settings['consultant_model_pins'] = models
        return dict(row,model_name=models.get(stable,row['model_name']))

    def connection_save(self, old: str, values: Dict[str, Any], clear_key: bool = False,
                        from_current: bool = False) -> Dict[str, Any]:
        """Add (old blank) or change a connection. from_current saves the one in use."""
        values = values or {}
        with self._lock:
            _fresh(self)
            rows = app._profiles(self._settings)
            old_l = str(old or "").strip().lower()
            idx = next((i for i, r in enumerate(rows) if r["name"].lower() == old_l), None) \
                if old_l else None
            if old_l and idx is None:
                return {"ok": False, "errors": {"_": "That connection is no longer in the list."}}
            was = Api._conn_row(rows[idx]) if idx is not None else None
            base = Api._conn_row(self._settings) if from_current else (was or {})
            name = " ".join(str(values.get("name") or "").split())
            url = str(values.get("server_url") or "").strip()
            errs: Dict[str, str] = {}
            if not name:
                errs["name"] = "Give it a name."
            elif len(name) > 60:
                errs["name"] = "At most 60 characters."
            elif any(r["name"].lower() == name.lower() for i, r in enumerate(rows) if i != idx):
                errs["name"] = "You already have a connection with that name."
            elif idx is None and len(rows) >= app.CONNECTION_PROFILES_MAX:
                errs["name"] = "The list is full (%d). Delete one first." \
                    % app.CONNECTION_PROFILES_MAX
            if _url_error(url):
                errs["server_url"] = _url_error(url)
            new = {"server_url": url, "model_name": str(values.get("model_name") or "").strip(),
                   "provider_routing": str(values.get("provider_routing") or "").strip()}
            if not new["model_name"]:
                errs["model_name"] = "Choose a model."
            for k in app.PROFILE_BLANKS:
                new[k], e = coerce(k, str(values.get(k) or "").replace(",", ""))
                if e:
                    errs[k] = e
            new["api_key"], e = _pick_key(values.get("api_key"), clear_key, base.get("api_key"),
                                          base.get("server_url"), url)
            if app.plan.is_plan(url):
                new["api_key"], e = "", ""
            if e:
                errs["api_key"] = e
            if errs:
                return {"ok": False, "errors": errs}
            active = from_current or (idx is not None
                                      and self._active_name()[0] == rows[idx]["name"])
            consults = was is not None and app.consultant_connection(self._settings) == rows[idx]['name']
            row = dict(new, name=name,
                       kind="openrouter" if app.is_router_url(url) else "server")
            self._consultant_identity(rows[idx]['name'] if idx is not None else '', name)
            for key in REVIEWERS if idx is not None else ():
                if app.picked_connection(self._settings.get(key)).lower() == rows[idx]["name"].lower():
                    self._settings[key] = "use:" + name
            if idx is not None and old_l != name.lower():
                # Chats and projects keep the name of their connection. The main window changes it there (_follow_renames).
                self._settings["connection_renamed"] = [*(self._settings.get("connection_renamed") or []), [rows[idx]["name"], name]]
            if idx is None:
                rows.append(row)
            else:
                rows[idx] = row
            self._settings["connection_profiles"] = rows
            if active:
                self._adopt(Api._conn_row(row))
            if was and (was['server_url'],was['model_name']) != (url,row['model_name']):
                self._consultant_model(name,row,reset=True)
            if consults:
                self._set_consultant(Api._consultant_from(self._consultant_model(name,row)))
            return self._done("Saved %s" % name, name=name)

    def connection_duplicate(self, name: str) -> Dict[str, Any]:
        with self._lock:
            _fresh(self)
            rows = app._profiles(self._settings)
            src = next((r for r in rows if r["name"] == name), None)
            if src is None or len(rows) >= app.CONNECTION_PROFILES_MAX:
                return {"ok": False, "message": "That connection is no longer in the list."
                        if src is None else "The list is full. Delete one first."}
            taken = {r["name"].lower() for r in rows}
            n, new = 1, ""
            while not new or new.lower() in taken:
                new = name[:50] + (" copy" if n == 1 else " copy %d" % n)
                n += 1
            self._consultant_identity('',new)
            rows.insert(rows.index(src) + 1, dict(src, name=new))
            self._settings["connection_profiles"] = rows
            return self._done("Copied to %s" % new, name=new)

    def connection_delete(self, name: str) -> Dict[str, Any]:
        with self._lock:
            _fresh(self)
            if self._active_name()[0] == name:
                return {"ok": False, "message": "That one is in use. Switch to another first."}
            if not any(r['name']==name for r in app._profiles(self._settings)):
                return dict(ok=False,message='Connection no longer exists.')
            if self._settings.get("consultant2_profile") == name:
                self._settings["consultant2_profile"] = ""
            import uuid
            self._consultant_identity(name,uuid.uuid4().hex + uuid.uuid4().hex)
            self._settings = app.profile_delete(self._settings, name)
            return self._done("Deleted %s" % name)

    def connection_models(self, old: str, url: str, key: str,
                          from_current: bool = False) -> Dict[str, Any]:
        """The model list for the connection being edited. A blank key uses the saved one, and
        only for the server it was saved for."""
        if _url_error(str(url or "").strip()):
            return {"ok": False, "ids": [], "loaded": [], "rows": [],
                    "message": _url_error(str(url or "").strip())}
        with self._lock:
            _fresh(self)
            base = self._settings if from_current else app.profile_apply(self._settings, old)
            use, _e = _pick_key(key, False, base.get("api_key"), base.get("server_url"), url)
        return self.refresh_models(str(url).strip(), use)

    def connection_test(self) -> Dict[str, Any]:
        """Is the server in use answering, and does it have the model?"""
        with self._lock:
            _fresh(self)
            cur = Api._conn_row(self._settings)
        res = self.refresh_models(cur["server_url"], cur["api_key"])
        ids, loaded = res.get("ids") or [], res.get("loaded") or []
        known = cur["model_name"] in ids
        return {"ok": bool(ids), "known": known, "model": cur["model_name"],
                "server_url": cur["server_url"],
                "loaded": loaded[0] if len(loaded) == 1 and not known else "",
                "message": ("Connected" if known else
                            "Connected, but this server does not list %s" % cur["model_name"])
                if ids else res.get("message") or "No answer from the server"}

    def connection_set_model(self, model: str, server_url: str) -> Dict[str, Any]:
        """Change only the model of the connection in use (and of its saved row)."""
        model = str(model or "").strip()
        with self._lock:
            _fresh(self)
            cur = Api._conn_row(self._settings)
            if not model or cur["server_url"] != server_url:
                return {"ok": False, "message": "The connection changed meanwhile. Try again."}
            name, _exact = self._active_name()
            rows = app._profiles(self._settings)
            for r in rows:
                if name and r["name"] == name:
                    self._consultant_identity(name, name)
                    # A main-only change must not retarget the consultant.
                    # Retain its endpoint and stable per-model identity.
                    if self._settings.get('expert_connection')==name:
                        previous=self._settings.get('expert_model') or self._consultant_model(name,r)['model_name']
                        self._consultant_model(name,r,remember=previous)
                    r["model_name"] = model
            self._settings["connection_profiles"] = rows
            self._adopt(dict(cur, model_name=model))
            return self._done("Now using %s" % model)

    # ── consultant ───────────────────────────────────────────────────────
    def _set_consultant(self, row: Dict[str, str]) -> None:
        self._settings["expert_server_url"] = row["server_url"]
        self._settings["expert_api_key"] = row["api_key"]
        self._settings["expert_model"] = row["model"]
        self._model_entries = []
        self._normalize_models(self._settings)

    def consultant_parameters(self, slot, identity, action, values):
        with self._lock:
            _fresh(self)
            ep=app.consultant_slot(self._settings,slot)
            spec=app.consultant_controls(self._settings,ep) if ep else None
            if not spec or spec['id']!=identity or action not in ('save','reset','verify'):
                return dict(ok=False,message='Consultant changed. Reopen this page.')
            try:
                clean=app.consultant_validate(spec,{} if action=='reset' else values)
            except ValueError as exc:
                return dict(ok=False,message=str(exc))
            if action!='verify':
                profiles=dict(self._settings.get('consultant_profiles') or {})
                if clean:
                    profiles[identity]=clean
                else:
                    profiles.pop(identity,None)
                self._settings['consultant_profiles']=profiles
                return self._done('Consultant settings saved.' if clean else 'Overrides removed.')
            if not clean or not spec['supported']:
                return dict(ok=False,message='Choose supported overrides to verify.')
            kw=dict(model=ep['model'],messages=[dict(role='user',content='Reply OK.')],max_tokens=app.EXPERT_MAX_TOKENS)
            if ep.get('provider'):
                kw['extra_body']=dict(provider=ep['provider'])
            effective=app.consultant_apply(self._settings,ep,kw,draft=clean)
        try:
            client=app._openai_class()(base_url=ep['url'],api_key=ep['key'],timeout=30,max_retries=0)
            with client:
                client.chat.completions.create(**kw)
            return dict(ok=True,message='Accepted (not proof of effect): '+effective)
        except Exception as exc:
            return dict(ok=False,message='Verification failed ('+type(exc).__name__+'): '+effective)

    def consultant2_set(self, name: str) -> Dict[str, Any]:
        with self._lock:
            _fresh(self)
            if name:
                row = app.profile_apply(self._settings, name)
                if not row.get("server_url") or not row.get("model_name"):
                    return {"ok":False,"message":"Choose a saved connection with a model."}
                if not app.helper_allowed(self._settings,row["server_url"]):
                    return {"ok":False,"message":"Direct OpenAI API billing is disabled with ChatGPT."}
                if "consultant2" in app.endpoint_names(self._settings):
                    return {"ok":False,"message":"Rename the subagent endpoint named consultant2 first."}
            self._settings["consultant2_profile"] = name
            return self._done("Consultant 2: "+(name or "Off"))

    def consultant_set(self, mode: str, values: Optional[Dict[str, Any]] = None,
                       clear_key: bool = False) -> Dict[str, Any]:
        """"off", "use:<connection name>", or "custom" with its own server, key and model."""
        values = values or {}
        with self._lock:
            _fresh(self)
            if mode == "off":
                self._settings["expert_model"] = ""      # the server and key stay for next time
                return self._done("Consultant off")
            if str(mode).startswith("use:"):
                vals = app.profile_apply(self._settings, mode[4:])
                row = Api._conn_row(vals) if vals else {}
                if not row or _url_error(row["server_url"]) or not row["model_name"]:
                    return {"ok": False, "message": "That connection needs a server and a model."}
                if not app.helper_allowed(self._settings,row["server_url"]):
                    return {"ok":False,"message":"Direct OpenAI API billing is disabled with ChatGPT."}
                self._settings["expert_connection"]=mode[4:]
                self._set_consultant(Api._consultant_from(self._consultant_model(mode[4:],row)))
                return self._done("Consultant: %s" % mode[4:])
            old = self._consultant_row()
            url, model = (str(values.get(k) or "").strip() for k in ("server_url", "model"))
            errs = {}
            if _url_error(url):
                errs["server_url"] = _url_error(url)
            if not model:
                errs["model"] = "Choose a model."
            # "sk-local" is our own stand-in for "no key", free to go to any server
            key, e = _pick_key(values.get("api_key"), clear_key,
                               "" if old["api_key"] == "sk-local" else old["api_key"],
                               old["server_url"], url)
            if e:
                errs["api_key"] = e
            if errs:
                return {"ok": False, "errors": errs}
            self._settings['expert_connection'] = ''
            self._set_consultant({"server_url": url, "api_key": key or "sk-local",
                                  "model": model})
            return self._done("Consultant saved")

    def consultant_models(self, url: str, key: str) -> Dict[str, Any]:
        with self._lock:
            _fresh(self)
            old = self._consultant_row()
        use, _e = _pick_key(key, False, old["api_key"], old["server_url"], url)
        return self.refresh_expert_models((url or "").strip(), use or "sk-local")

    def parse_snippet(self, text: str) -> Dict[str, Any]:
        """Extract connection details from a pasted OpenRouter snippet or JSON."""
        got = app.parse_connection_snippet(text)
        if not got:
            return {"ok": False,
                    "message": "Nothing recognised. Paste the Python (OpenAI) sample "
                               "or a JSON object with base_url / api_key / model."}
        return {"ok": True, "values": got,
                "message": "Found: " + ", ".join(sorted(got))}

    def skills_install(self, names: List[str]) -> Dict[str, Any]:
        """Download the selected catalog folders into the skills dir.

        Installed skills stay DISABLED (the app's own default): adding a skill
        must not silently inject it into every prompt.
        """
        by_name = {r.get("name", ""): r for r in app._catalog_records()}
        results = []
        ok_n = 0
        for name in names or []:
            rec = by_name.get(name)
            if not rec:
                results.append({"name": name, "ok": False, "message": "not in catalog"})
                continue
            folder = app._skill_folder_key(rec)
            dest = app._skill_install_dir(folder)
            if dest is None:
                results.append({"name": name, "ok": False, "message": "unsafe path blocked"})
                continue
            ok, msg = app._skill_folder_download(folder, dest)
            ok_n += 1 if ok else 0
            results.append({"name": name, "ok": bool(ok), "message": msg})
        return {"ok": True, "installed": ok_n, "results": results}

    def skills_toggle(self, name: str, enabled: bool) -> Dict[str, Any]:
        """Add/remove one skill from the opt-in enabled list."""
        with self._lock:
            _fresh(self)
            cur = [n for n in app._enabled_skill_names(self._settings)
                   if n.strip().lower() != (name or "").strip().lower()]
            if enabled and (name or "").strip():
                cur.append(name.strip())
            self._settings["skills_enabled"] = cur
            if not self._persist():
                return {"ok": False, "message": "Could not save"}
            return {"ok": True, "enabled": cur}

    # ── MCP ────────────────────────────────────────────────────────────────
    def _mcp_rows(self) -> List[dict]:
        # Reuse the app's own sanitizer rather than duplicating its rules. It is a
        # plain method that reads only self.settings, so a throwaway holder works.
        holder = type("_Cfg", (), {})()
        holder.settings = self._settings
        return app.DeskpilotApp._mcp_servers_cfg(holder)

    def mcp_list(self) -> Dict[str, Any]:
        return {"ok": True, "servers": self._mcp_rows(),
                "max": getattr(app, "MCP_MAX_SERVERS", 8)}

    # ---- Batch 6: named model endpoints ----------------------------------------------
    # The editor writes the same list resolve_agent_endpoint() reads, so what you see
    # here is exactly what a subagent can be pinned to. Validation lives here rather than
    # in the UI because the resolver treats a half-configured row as UNCONFIGURED, and a
    # row that silently cannot be used is worse than one that refuses to save.
    def _endpoint_rows(self) -> List[Dict[str, str]]:
        rows = self._settings.get("endpoints")
        if not isinstance(rows, list):
            return []
        out = []
        for r in rows:
            if isinstance(r, dict):
                out.append({"name": str(r.get("name") or ""),
                            "server_url": str(r.get("server_url") or ""),
                            "api_key": str(r.get("api_key") or ""),
                            "model": str(r.get("model") or ""),
                            # Agent-team Batch A: optional manual window, 0 = detect. Kept
                            # through every edit - this method used to rebuild rows from four
                            # named keys, which would silently drop any field it did not name.
                            "context_window": Api._ctx_int(r.get("context_window"))})
        return out

    @staticmethod
    def _ctx_int(v: Any) -> int:
        """A stored context_window as an int, 0 when blank or unusable."""
        try:
            n = int(float(str(v).replace(",", "").strip() or 0))
        except (TypeError, ValueError, OverflowError):
            return 0
        return n if n > 0 else 0

    @staticmethod
    def _ctx_check(v: Any) -> Tuple[int, str]:
        """Validate a typed context length: (value, error). Blank or 0 means detect it."""
        s = str(v if v is not None else "").replace(",", "").strip()
        if not s or s == "0":
            return 0, ""
        try:
            n = int(float(s))
        except (TypeError, ValueError, OverflowError):
            return 0, "Context length must be a whole number of tokens, or blank to detect it."
        if not (128 <= n <= 64_000_000):
            return 0, "Context length must be between 128 and 64,000,000 tokens (or blank)."
        return n, ""

    def endpoints_list(self) -> Dict[str, Any]:
        rows = self._endpoint_rows()
        # Report which are USABLE, so the panel can mark a half-filled row rather than
        # letting the user believe a model is configured when a subagent would fall back.
        for r in rows:
            r["usable"] = bool(r["name"] and r["server_url"] and r["model"])
            r["has_key"] = bool(r.pop("api_key"))     # v1.2.156: the key itself stays here
        return {"ok": True, "endpoints": rows,
                "primary": str(self._settings.get("model_name") or "")}

    def endpoint_add(self, name: str, server_url: str, api_key: str,
                     model: str, context_window: Any = 0) -> Dict[str, Any]:
        name = (name or "").strip()
        server_url = (server_url or "").strip()
        model = (model or "").strip()
        errs: Dict[str, str] = {}
        ctx, ctx_err = Api._ctx_check(context_window)
        if ctx_err:
            errs["context_window"] = ctx_err
        if not name:
            errs["name"] = "A name is required - it is what the assistant passes to delegate_task."
        elif any(c in name for c in " \t"):
            errs["name"] = "Use one word: spaces make the name awkward to pass."
        if not server_url:
            errs["server_url"] = "A URL is required."
        elif not (server_url.startswith("http://") or server_url.startswith("https://")):
            errs["server_url"] = "Must start with http:// or https://"
        if not model:
            errs["model"] = "A model ID is required - use the model list, do not guess."
        with self._lock:
            _fresh(self)
            rows = self._endpoint_rows()
            if name and any(r["name"] == name for r in rows):
                errs["name"] = "An endpoint named '%s' already exists." % name
            if errs:
                return {"ok": False, "errors": errs}
            rows.append({"name": name, "server_url": server_url,
                         "api_key": (api_key or "").strip(), "model": model,
                         "context_window": ctx})
            self._settings["endpoints"] = rows
            if not self._persist():
                return {"ok": False, "errors": {"_": "Could not save"}}
            return Api.endpoints_list(self)

    def endpoint_remove(self, name: str) -> Dict[str, Any]:
        name = (name or "").strip()
        with self._lock:
            _fresh(self)
            rows = [r for r in self._endpoint_rows() if r["name"] != name]
            self._settings["endpoints"] = rows
            if not self._persist():
                return {"ok": False, "errors": {"_": "Could not save"}}
            return Api.endpoints_list(self)

    def endpoint_update(self, old_name: str, name: str, server_url: str,
                        api_key: str, model: str, context_window: Any = 0,
                        clear_key: bool = False) -> Dict[str, Any]:
        """Edit an existing endpoint in place. v1.2.135.

        Same validation as endpoint_add, except the duplicate-name check ignores the row
        being edited (renaming a row to itself is not a duplicate). The row is REPLACED in
        position so the list order does not jump around after an edit.

        An empty api_key means "leave the stored key alone" rather than "clear it": the
        panel never sends a real key back to the browser, so treating blank as a clear
        would silently wipe a working credential every time someone fixed a typo in the URL.
        """
        old_name = (old_name or "").strip()
        name = (name or "").strip()
        server_url = (server_url or "").strip()
        model = (model or "").strip()
        errs: Dict[str, str] = {}
        if not name:
            errs["name"] = "A name is required."
        elif any(c in name for c in " \t"):
            errs["name"] = "Use one word: spaces make the name awkward to pass."
        if not server_url:
            errs["server_url"] = "A URL is required."
        elif not (server_url.startswith("http://") or server_url.startswith("https://")):
            errs["server_url"] = "Must start with http:// or https://"
        if not model:
            errs["model"] = "A model ID is required."
        ctx, ctx_err = Api._ctx_check(context_window)
        if ctx_err:
            errs["context_window"] = ctx_err
        with self._lock:
            _fresh(self)
            rows = self._endpoint_rows()
            idx = next((i for i, r in enumerate(rows) if r["name"] == old_name), None)
            if idx is None:
                return {"ok": False, "errors": {"_":
                        "No endpoint named '%s' - it may have been removed." % old_name}}
            if name and any(r["name"] == name for i, r in enumerate(rows) if i != idx):
                errs["name"] = "An endpoint named '%s' already exists." % name
            # v1.2.156: kept only for the same server - it used to follow a changed address
            key, key_err = _pick_key(api_key, clear_key, rows[idx].get("api_key"),
                                     rows[idx].get("server_url"), server_url)
            if key_err:
                errs["api_key"] = key_err
            if errs:
                return {"ok": False, "errors": errs}
            # Unlike the key, a blank context length DOES mean "clear it" (back to detect):
            # the panel always sends the field's current value, so blank is a real choice.
            rows[idx] = {"name": name, "server_url": server_url,
                         "api_key": key,
                         "model": model, "context_window": ctx}
            self._settings["endpoints"] = rows
            if not self._persist():
                return {"ok": False, "errors": {"_": "Could not save"}}
            return Api.endpoints_list(self)

    def endpoint_models(self, server_url: str, api_key: str, old: str = "") -> Dict[str, Any]:
        """List the models a candidate endpoint actually serves.

        Reuses the same probe ask_expert uses, so an endpoint typed here is verified
        against the server rather than trusted. A model ID guessed from memory is the
        most common way a second endpoint silently answers 400. While editing (`old`), a blank
        key means the saved one; a local server with no key is asked without one.
        """
        with self._lock:
            _fresh(self)
            row = next((r for r in self._endpoint_rows() if old and r["name"] == old), {})
        use, _e = _pick_key(api_key, False, row.get("api_key"), row.get("server_url"), server_url)
        return self.refresh_expert_models((server_url or "").strip(), use or "sk-local")

    # ---- v1.2.147: the Team panel -------------------------------------------------------
    # What app.agent_team() reads when the assistant hires. One member is saved at a time, as its
    # fields change; only members with something filled in are stored.
    def claude_status(self) -> Dict[str, Any]:
        """Can Claude Code be used here? It starts the program, so the page asks once, when it shows the line."""
        ok, text = app.claude_code.status(app._child_env())
        return {"ok": ok, "text": text}

    def team_list(self) -> Dict[str, Any]:
        _fresh(self)
        eps = app.endpoint_names(self._settings)
        rows = [dict(m, name=nm, endpoint_ok=(not m["endpoint"]) or
                     bool(app.agent_endpoint_canon(self._settings, m["endpoint"])))
                for nm, m in app.agent_team(self._settings).items()]
        # names and models only: review_endpoints also holds the servers' keys
        on = bool(self._settings.get("agent_review", True))
        revs, note = app.review_endpoints(self._settings)
        return {"ok": True, "members": rows, "endpoints": eps,
                "main_model": str(self._settings.get("model_name") or ""),
                "consultant": str(self._settings.get("expert_model") or "")
                if app.consultant_ready(self._settings) else "",
                "consultant2": (app.consultant_slot(self._settings,"consultant2") or {}).get("model",""),
                "role_max": app.AGENT_ROLE_MAX, "instr_max": app.AGENT_INSTR_MAX,
                "tester_choices": app.tester_choices(self._settings),
                "reviews_on": on, "review_note": note,
                "reviewers": [{"name": r["name"], "model": r["model"], "where": r["where"]}
                              for r in revs]}

    def team_save(self, name: str, role: str, endpoint: str,
                  instructions: str) -> Dict[str, Any]:
        """Save one member. All three blank = back to 'the assistant decides'."""
        nm = app.agent_name_canon(name)
        role = " ".join((role or "").split())
        endpoint = (endpoint or "").strip()
        instructions = (instructions or "").strip()
        if not nm:
            return {"ok": False, "error": "'%s' is not one of the team's names." % name}
        if len(role) > app.AGENT_ROLE_MAX:
            return {"ok": False, "error": "Keep the role short - at most %d characters."
                    % app.AGENT_ROLE_MAX}
        if len(instructions) > app.AGENT_INSTR_MAX:
            return {"ok": False, "error": "Instructions: at most %d characters - they are sent "
                    "with every job." % app.AGENT_INSTR_MAX}
        with self._lock:
            _fresh(self)
            team = app.agent_team(self._settings)
            # an extra model that was removed may stay as it is; it cannot be picked anew
            if endpoint and endpoint != team[nm]["endpoint"] and \
                    not app.agent_endpoint_canon(self._settings, endpoint):
                return {"ok": False, "error": "There is no extra model named '%s'." % endpoint}
            team[nm] = {"role": role, "endpoint": endpoint, "instructions": instructions}
            self._settings["agent_team"] = {k: m for k, m in team.items() if any(m.values())}
            if not self._persist():
                return {"ok": False, "error": "Could not save the settings file."}
            return {"ok": True}

    def mcp_add(self, name: str, command: str, args: str, env: str) -> Dict[str, Any]:
        name = (name or "").strip()
        command = (command or "").strip()
        if not name or not command:
            return {"ok": False, "errors": {"name": "Name and Command are both required."}}
        with self._lock:
            _fresh(self)
            servers = self._mcp_rows()
            if any(s["name"] == name for s in servers):
                return {"ok": False, "errors": {"name": f"A server named '{name}' already exists."}}
            limit = getattr(app, "MCP_MAX_SERVERS", 8)
            if len(servers) >= limit:
                return {"ok": False, "errors": {"name": f"Maximum of {limit} servers."}}
            servers.append({
                "name": name,
                "command": command,
                "args": app._parse_args_list(args or ""),
                "env": app._parse_env_pairs(env or ""),
            })
            self._settings["mcp_servers"] = servers
            if not self._persist():
                return {"ok": False, "errors": {"_": "Could not save"}}
            return {"ok": True, "servers": servers}

    def mcp_remove(self, name: str) -> Dict[str, Any]:
        with self._lock:
            _fresh(self)
            servers = [s for s in self._mcp_rows() if s["name"] != name]
            self._settings["mcp_servers"] = servers
            if not self._persist():
                return {"ok": False, "message": "Could not save"}
            return {"ok": True, "servers": servers}

    # ── system prompt (the ⇌ editor) ───────────────────────────────────────
    def prompt_get(self) -> Dict[str, Any]:
        """The editable SYSTEMPROMPT.md, plus the assembled "as sent" view.

        Two separate texts on purpose. The FILE is what Save writes; "as sent" is
        what the model receives. They are NOT the same thing - sync regenerates
        every managed block and the assembler injects more - so the UI must render
        the second read-only: editing it and saving would bake a timestamp and the
        app-owned blocks into the file.
        """
        name = getattr(app, "SYSTEMPROMPT_NAME", "SYSTEMPROMPT.md")
        try:
            path = app.system_prompt_file()
            text = app.system_prompt_text()
            exists = path.is_file()
        except Exception as e:
            return {"ok": False, "message": "Could not read %s: %s" % (name, e)}
        try:
            blocks = sorted({k for k, _s, _e in app._sp_managed_spans(text)})
        except Exception:
            blocks = []
        try:
            unknown = list(app._unknown_prompt_tokens())
        except Exception:
            unknown = []
        sent, sent_err = "", ""
        try:
            # studio=False: this window has no chat, so it shows what a normal
            # chat sends. Studio modes and the active project's memory block are
            # per-chat and are NOT in this text - said out loud in sent_note
            # rather than left for the user to discover.
            msg = app.build_system_message(str(self._settings.get("file_workspace") or ""),
                                           studio=False)
            sent = "" if msg is None else str(msg.get("content") or "")
        except Exception as e:
            sent_err = str(e)
        # Block offsets come from the app's own scanner. SP_MARK uses ONE marker string for
        # both ends of a block, so a JS regex would be a second parser free to disagree about
        # where the app-owned regions are - and this view's whole job is to show them.
        sent_blocks = []
        try:
            sent_blocks = [{"kind": k, "start": s, "end": e}
                           for k, s, e in app._sp_managed_spans(sent)]
        except Exception:
            pass
        return {"ok": True, "path": str(path), "exists": exists, "name": name,
                "text": text, "sent": sent, "sent_err": sent_err,
                "sent_blocks": sent_blocks,
                # The persona lives in Settings, not in the file: sync renders it INTO the file
                # as the persona block, so the panel must read/write the SETTING.
                "persona": str(self._settings.get("custom_system_prompt") or ""),
                "persona_in_file": "persona" in blocks,
                "sent_note": ("Assembled for a chat with Studio off. A chat's own "
                              "project memory block, its Studio mode, and the date "
                              "stamp the app appends to your latest message are not "
                              "shown here."),
                "enabled": bool(self._settings.get("custom_system_prompt_enabled", True)),
                "blocks": blocks, "unknown": unknown,
                "cap": int(getattr(app, "CUSTOM_PROMPT_MAX", 0) or 0),
                "size": len(text)}

    def prompt_reset(self, which: str, baseline: str, persona: str,
                     enabled: bool, token: str = "") -> Dict[str, Any]:
        """Preview first. Recheck the displayed prompt and settings before committing."""
        with self._lock:
            try:
                _fresh(self)
                path = app.system_prompt_file()
                raw = path.read_bytes()
                original = app._sp_norm(raw.decode("utf-8"))
                current = str(self._settings.get("custom_system_prompt") or "")
                switch = bool(self._settings.get("custom_system_prompt_enabled", True))
                if (original != app._sp_norm(baseline) or current != persona or switch != enabled):
                    raise ValueError("The prompts changed. Reload before resetting.")
                if self._path.exists() and json.loads(self._path.read_text("utf8")) != self._settings:
                    raise ValueError("Settings changed. Reopen Settings before resetting.")
                preview = app.reset_prompt_text(self._settings, original, which)
                if not preview or len(preview.encode("utf8")) >= app.SYSTEMPROMPT_READ_MAX:
                    raise ValueError("The resulting prompt is empty or too large.")
                state_path = app._sp_state_path()
                state = app._sp_read_state()
                signature = hashlib.sha256(json.dumps(
                    [which, original, current, switch, preview, state], sort_keys=True
                ).encode()).hexdigest()
                if not token:
                    return {"ok": True, "preview": preview, "token": signature}
                if token != signature:
                    raise ValueError("The preview is out of date. Review the reset again.")
                folder = path.parent / "prompt-backups"
                folder.mkdir(exist_ok=True)
                backup = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=folder))
                (backup / path.name).write_bytes(raw)
                (backup / "custom-prompt.json").write_text(json.dumps(dict(
                    custom_system_prompt=current, custom_system_prompt_enabled=switch
                ), ensure_ascii=False, indent=2), encoding="utf8")
                if state_path.exists():
                    (backup / state_path.name).write_bytes(state_path.read_bytes())
                if path.read_bytes() != raw:
                    raise ValueError("The file changed during backup. Reload and try again.")
                updated = dict(self._settings)
                if which in ("custom","both"):
                    updated.update(custom_system_prompt="", custom_system_prompt_enabled=True)
                before = self._settings
                new_text = preview + "\n"
                app._atomic_write(path, new_text)
                app._SP_CACHE.clear()
                try:
                    if which != "custom":
                        opt = ["persona"] if which=="system" and "persona" in state.get("opted_out",[]) else []
                        app._atomic_write(state_path, json.dumps(dict(
                            opted_out=opt, reason="reset",
                            sha256=hashlib.sha256(new_text.encode()).hexdigest(),
                            kinds=[k for k,_,_ in app._sp_managed_spans(preview)])))
                    if updated != before:
                        self._settings = updated
                        if not self._persist():
                            raise OSError("Could not save the custom prompt.")
                except Exception:
                    self._settings = before
                    app._atomic_write(path, raw.decode("utf8"))
                    app._SP_CACHE.clear()
                    if which != "custom":
                        app._atomic_write(state_path, json.dumps(state))
                    raise
                return dict(self.prompt_get(), backup=str(backup))
            except Exception as exc:
                return {"ok": False, "message": str(exc)}

    def _persist_for_prompt(self, updated: Dict[str, Any]) -> bool:
        # save_prompt_text() may write the persona back into the settings dict it
        # was handed; adopt that dict so the Next store gets it, and keep the
        # window's own copy in sync for the next prompt_get().
        self._settings = updated
        return self._persist()

    def prompt_save(self, text: str, baseline: str) -> Dict[str, Any]:
        """Save through the ONE contract (v1.2.27) - no guard is reimplemented here.

        `baseline` must be what prompt_get() returned, normalised. The lost-update
        guard compares it against the disk, so a Settings save or a skill toggle in
        another window refuses this write instead of being silently overwritten.
        """
        with self._lock:
            _fresh(self)
            try:
                res = app.save_prompt_text(text, self._settings,
                                           app._sp_norm(baseline or ""),
                                           persist=self._persist_for_prompt)
            except Exception as e:
                return {"ok": False, "message": "Save failed: %s" % e, "warn": True,
                        "text": "", "touched": [], "unknown": [], "refused": ""}
            if res.get("ok"):
                res["enabled"] = bool(self._settings.get("custom_system_prompt_enabled",
                                                         True))
            return res

    def prompt_release(self, kind: str, text: str) -> Dict[str, Any]:
        """Cut one managed block out of the buffer. Pure - the user still presses Save,
        so the lost-update guard applies to a released block like any other edit."""
        try:
            return app.release_prompt_block(text, (kind or "").strip())
        except Exception as e:
            return {"ok": False, "message": "Could not release that block: %s" % e,
                    "text": text}

    def prompt_toggle(self, enabled: bool) -> Dict[str, Any]:
        """Gate the prompt WITHOUT discarding it (the setting keeps the text)."""
        with self._lock:
            _fresh(self)
            self._settings["custom_system_prompt_enabled"] = bool(enabled)
            # Same order as the Tk toggle (deskpilot.py _on_prompt_toggled): persist
            # first, THEN sync - the persona lives in the file, so the block must be
            # rewritten from the setting that is now on disk.
            if not self._persist():
                return {"ok": False, "message": "Could not save"}
            try:
                app.sync_system_prompt(self._settings, "prompt-toggle")
            except Exception:
                pass
            return self.prompt_get()

    def prompt_persona_save(self, text: str) -> Dict[str, Any]:
        """Store the custom system prompt (the persona) and re-sync the file.

        The SETTING is authoritative, not the file block: sync_system_prompt() regenerates the
        persona block from this value on every save, startup and toggle, which is exactly why
        typing into the file's persona block is lost. Same order as the Tk toggle - persist,
        then sync - so the file is rewritten from the value now on disk."""
        with self._lock:
            txt = str(text or "")
            cap = int(getattr(app, "CUSTOM_PROMPT_MAX", 0) or 0)
            if cap and len(txt) > cap:
                return {"ok": False,
                        "message": "Custom prompt is %d chars; the limit is %d."
                                   % (len(txt), cap)}
            _fresh(self)
            self._settings["custom_system_prompt"] = txt
            if not self._persist():
                return {"ok": False, "message": "Could not save"}
            try:
                app.sync_system_prompt(self._settings, "persona-edit")
            except Exception:
                pass
            return self.prompt_get()

    # ── browse ──────────────────────────────────────────────────────────────
    def set_basic(self, basic: bool) -> dict:
        with self._lock:
            _fresh(self)
            self._settings["settings_basic"] = bool(basic)
            return {"ok": self._persist()}

    def configuration(self, action: str) -> dict:
        """Only transfer typed preferences. Never transfer endpoints, secrets or permissions."""
        import webview
        from settings_schema import FIELDS
        keys = {k for k, f in FIELDS.items()
                if not f.get("panel") and f["type"] in ("int", "float", "sampler", "bool")
                and k not in ("allow_local_network", "agent_review_shell", "main_review_shell")}
        if action not in ("export", "import"):
            return {"error": "Unknown configuration action."}
        writing = action == "export"
        try:
            opts = dict(file_types=("JSON (*.json)",))
            if writing:
                opts["save_filename"] = "DeskPilot-preferences.json"
            result = self._win.create_file_dialog(webview.SAVE_DIALOG if writing else webview.OPEN_DIALOG, **opts)
            if not result:
                return {"cancelled": True}
            path = Path(result[0] if isinstance(result, (tuple, list)) else result)
            if path.resolve() == self._path.resolve():
                return {"error": "Choose a separate preferences file."}
            if writing:
                with self._lock:
                    _fresh(self)
                    values = build_payload(self._settings)["values"]
                values = {k: values[k] for k in sorted(keys)}
            else:
                if path.stat().st_size > 256000:
                    raise ValueError("Preferences file is too large.")
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict) or raw.get("format") != "DeskPilot-preferences-1":
                    raise ValueError("Choose an exported DeskPilot preferences file.")
                values = raw.get("values")
                if isinstance(values, dict):
                    values = app._carry_reviewers(values)      # a file from before 1.4.0
                if not isinstance(values, dict) or not values or set(values) - keys - {"reviewer_1", "reviewer_2"}:
                    raise ValueError("This file includes unsupported settings or contains no preferences.")
            checked = {}
            for k, v in values.items():
                if FIELDS[k]["type"] == "bool" and not isinstance(v, bool):
                    raise ValueError("Expected a switch value for " + k)
                if FIELDS[k]["type"] != "bool" and (isinstance(v, bool) or not isinstance(v, (int, float, str))):
                    raise ValueError("Expected a number for " + k)
                value, error = coerce(k, v)
                if error:
                    raise ValueError(error)
                checked[k] = "" if value is None else value
            if writing:
                text = json.dumps(dict(format="DeskPilot-preferences-1", values=checked), indent=2, allow_nan=False)
                app._atomic_write(path, text, keep_bak=False)
                return {"path": str(path)}
            return {"values": checked}
        except Exception as exc:
            return {"error": str(exc)[:260]}

    def pick_folder(self, label: str, current: str) -> str:
        import webview
        try:
            res = self._win.create_file_dialog(
                webview.FOLDER_DIALOG, directory=current or str(Path.home()))
        except Exception:
            return ""
        if not res:
            return ""
        return res[0] if isinstance(res, (list, tuple)) else str(res)

    # ── SOW 2026-12-06 H6: live checks for the agent folders ────────────────
    def check_folders(self, values: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The two agent folders as they are ON SCREEN: {key: {"error", "ok"}}. The form's own
        File Workspace is used when it is in `values` (the source folder must sit inside it)."""
        v = dict(self._settings)
        if isinstance(values, dict):
            v.update({k: values[k] for k in ("agents_dir", "deskpilot_source_dir",
                                             "file_workspace") if k in values})
        try:
            return app.agent_folder_report(v)
        except Exception as e:                                  # noqa: BLE001
            return {"agents_dir": {"error": "the check failed: %s" % e, "ok": ""},
                    "deskpilot_source_dir": {"error": "", "ok": ""}}

    # ── closing (v1.2.156) ───────────────────────────────────────────────
    def set_unsaved(self, flag: bool) -> None:
        """The page keeps this current; the window's X reads it (it cannot ask the page)."""
        self._unsaved = bool(flag)

    def close_seen(self) -> None:
        """The page is showing its "you have unsaved changes" question."""
        self._ask_unanswered = False

    def may_close(self) -> bool:
        """For the X button. A page that never answered the first X cannot block the second."""
        if self._closing_ok or not self._unsaved or self._ask_unanswered:
            return True
        self._ask_unanswered = True
        return False

    def cancel_exit(self) -> None:
        if self._owner_request is not None:
            self._owner_request.unlink(missing_ok=True)

    def close_now(self) -> None:
        self._closing_ok = True
        try:
            self._win.destroy()
        except Exception:
            pass


def resolve_profiles(isolated: bool, settings_path: Optional[Path] = None,
                     write_override: Optional[Path] = None):
    """(read_path, write_path, geometry_base) for this window's profile mode.

    isolated=True  (the Next launcher) - READ the live store so the fields show real
                     values, WRITE the Next store. That deliberate asymmetry is the
                     side-by-side requirement: the stable app must never be touched.
    isolated=False (the shipped app)   - READ and WRITE the same store, the one the
                     running app is using. Applied in the shipped app the split above
                     would write to a profile nothing reads, so Save would look like
                     it did nothing at all.

    Pure on purpose: run() starts pywebview's loop and cannot be called headlessly,
    and this is the decision that fails silently if wrong.
    """
    if isolated:
        read = settings_path or read_path()
        write = write_override or write_path()
        return read, write, next_data_dir()
    read = settings_path or app.SETTINGS_FILE
    write = write_override or read
    return read, write, Path(read).parent


def run(settings_path: Optional[Path] = None, *, isolated: bool = True,
        write_override: Optional[Path] = None) -> int:
    """Open the settings window.

    isolated=True  (the Next launcher) - READ the live store so the fields show
                     real values, WRITE the Next store, and point DATA_DIR at the
                     Next profile so the prompt file resolves there too. The whole
                     point is that the stable app is never touched.
    isolated=False (the shipped app)   - READ and WRITE the app's own store, and do
                     NOT retarget DATA_DIR. The split above is the isolation
                     requirement; used here it would write to a profile the running
                     app never reads, so Settings would look like it did nothing.

    Both call sites state the mode explicitly. Nothing infers it from the
    environment, because guessing wrong here fails silently.
    """
    import webview

    if isolated:
        # Must happen BEFORE anything touches the prompt file, and before Api is
        # built: without it the child edits the LIVE app's SYSTEMPROMPT.md.
        use_next_profile()
    read, write, geo_base = resolve_profiles(isolated, settings_path, write_override)
    settings = load_settings(read)

    html_path = _HERE / "settings_ui.html"
    html = with_edit_menu(html_path.read_text(encoding="utf-8"))

    payload = build_payload(settings)
    payload["basic"] = bool(settings.get("settings_basic"))
    html = html.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False)
                        .replace("</", "<\\/"))

    api = Api(None, settings, write)
    geo = load_geometry(geo_base)
    win = webview.create_window(
        "DeskPilot Settings",
        html=html,
        x=geo.get("x"), y=geo.get("y"),
        width=geo.get("width", 980), height=geo.get("height", 660),
        min_size=(760, 520),
        background_color="#16181d",
        # A child process has no Tk parent to stay above the main window, so the
        # first build appeared BEHIND it. focus=True + on_top=True is pywebview's
        # own answer - no Win32 SetForegroundWindow hacks needed.
        focus=True,
        # on_top=True is only for the OPENING moment: a child process has no Tk
        # parent, so without it the window appeared BEHIND the main app. It is
        # cleared on `shown` below, which is why the window is not permanently
        # unlosable any more.
        on_top=True,
        text_select=True,
        js_api=api,
    )
    api._win = win

    def _unpin(_e=None) -> None:
        """Front on open, normal window afterwards.

        unpin_topmost() goes through Win32 SetWindowPos, which the OS marshals to
        the UI thread, so running it on the thread pywebview uses for unlocked
        events is fine. Do NOT replace this with `win.on_top = False`: that writes
        a WinForms property from this thread and crashed the window (blank client
        area, "(Not Responding)", crash on close) on 2026-11-07.
        """
        try:
            unpin_topmost("DeskPilot Settings")
        except Exception:
            pass    # a window that stays pinned is the old annoyance, not a crash

    win.events.shown += _unpin

    def _remember_geometry() -> None:
        try:
            save_geometry({"x": win.x, "y": win.y,
                           "width": win.width, "height": win.height}, geo_base)
        except Exception:
            pass

    win.events.closing += _remember_geometry

    def _on_closing() -> Optional[bool]:
        """False keeps the window open. The question itself is asked by the page, from another
        thread: this handler holds the UI thread, so running JS here would deadlock."""
        if api.may_close():
            return None
        threading.Thread(target=lambda: win.evaluate_js("askClose()"), daemon=True).start()
        return False

    win.events.closing += _on_closing

    token = os.environ.pop("DESKPILOT_EDITOR_TOKEN", "")
    if not isolated and len(token) == 32 and all(c in "0123456789abcdef" for c in token):
        request = write.parent / (".settings-" + token)
        api._owner_request = request
        focus = request.with_suffix(".focus")
        def watch_owner():
            prompted = False
            while not api._closing_ok:
                time.sleep(.2)
                exiting = request.exists()
                if not exiting:
                    prompted = False
                if not focus.exists() and (not exiting or prompted):
                    continue
                focus.unlink(missing_ok=True)
                try:
                    win.restore()
                    win.show()
                except Exception:
                    pass
                if exiting and not prompted:
                    try:
                        prompted = bool(win.evaluate_js(
                            "typeof askClose === 'function' && (askClose(true), true)"))
                    except Exception:
                        pass
        win.events.loaded += lambda: threading.Thread(target=watch_owner, daemon=True).start()

    webview.start(debug=False)
    return 0


if __name__ == "__main__":
    # Running this file directly is the NEXT entry point, so it is the isolated
    # mode by definition. The shipped app does not go through here - it dispatches
    # --settings-window from deskpilot.main() and calls run(isolated=False).
    sys.exit(run(isolated=True))
