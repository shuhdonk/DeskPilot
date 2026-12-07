# -*- coding: utf-8 -*-
r"""One launch of the web shell, NO window, driven by test_persistence.py.

argv: <profile_dir> <setclose|boot>
Prints one line: RESULT {json}

No webview and no window: persistence is about the settings dict, the save path and what a fresh
construction reads back - all of which work headlessly. That keeps this fast enough to run on
every gate pass, which matters, because the slow version is the version people skip.

"setclose" writes through the Api (the same entry point the page uses), then calls w.on_close() -
the handler the title-bar X runs. Closing with win.destroy() instead skips on_closing entirely, and
a harness that did that reported green for a whole evening while the close handler was clobbering
the width. That is recorded in project memory; this file is the reason it stays recorded.
"""
import io, sys, os, json, pathlib
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

prof = pathlib.Path(sys.argv[1])
MODE = sys.argv[2] if len(sys.argv) > 2 else "boot"
here = pathlib.Path.cwd()
if not (here / "web_main.py").exists():
    here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))

import deskpilot as A
A.SETTINGS_FILE = prof / "deskpilot_settings.json"
A.CHATS_FILE = prof / "deskpilot_chats.json"
A.DATA_DIR, A.GEN_DIR = prof, prof / "generated_images"
import web_main

w = web_main.WebApp()
R = {}


def disk():
    d = json.loads((prof / "deskpilot_settings.json").read_text(encoding="utf-8"))
    return {k: d.get(k) for k in ("sidebar_width", "composer_height", "window_geometry",
                                  "sidebar_collapsed", "ui_font_size", "chat_font_size",
                                  "tool_permissions")}


try:
    if MODE == "setclose":
        api = web_main.Api(w)
        R["set_sidebar"] = api.set_sidebar_width(540)
        R["set_composer"] = api.set_composer_height(300)
        # Permissions are user intent too, and they are stored as a DICT - a close handler that
        # rewrote settings from a stale copy would flatten them silently.
        try:
            w.settings["tool_permissions"] = {"run_shell": "off", "grep": "always"}
            A.save_settings(w.settings)
        except Exception as e:
            R["perm_setup_error"] = type(e).__name__ + ": " + str(e)[:120]
        R["after_set"] = disk()
        # Report the guard's state BEFORE closing, so the parent can prove the width write was
        # reachable. on_close() sets _closed and tears state down, so this cannot be read after.
        R["sidebar_visible_at_close"] = bool(getattr(w, "_sidebar_visible", None))
        w.on_close()                       # the real close path, not destroy()
        R["after_close"] = disk()
    else:
        cs = w._chrome_state()
        R["boot"] = {k: cs.get(k) for k in ("sidebar_width", "composer_height", "sidebar",
                                            "ui_font_size", "chat_font_size")}
        R["at_boot"] = disk()
except BaseException as e:
    R["error"] = type(e).__name__ + ": " + str(e)[:300]

print("RESULT " + json.dumps(R))
