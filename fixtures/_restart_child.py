# -*- coding: utf-8 -*-
r"""One web-shell launch, driven by _verify_restart.py. A real file (not an embedded string) so
py_compile and node can check it - the first version of this harness had a JS paren bug that a
string template hid.

Usage:  py -3 _restart_child.py <profile_dir> <drag|boot>
Prints one line: RESULT {json}

"boot" reads only what a fresh launch applied. "drag" additionally drags the sash, reads the
store, and closes.

The JS constants are module-level and the launching code is under __main__, so the parent can
import and syntax-check the JS without starting a GUI.
"""
import io, sys, os, json, time, pathlib, threading

# NOTE: do NOT re-wrap sys.stdout at module import. The parent imports this file to syntax-check
# the JS below, and a second TextIOWrapper over sys.stdout.buffer means the FIRST wrapper gets
# collected and closes the shared file descriptor - the parent then dies with
# "ValueError: I/O operation on closed file" on its next print. Wrap only in __main__.

# PointerEvent, not MouseEvent: the sash uses pointer capture, and a synthetic MouseEvent starts
# nothing at all (asserted in _verify_grip.py) - a MouseEvent harness here would pass vacuously.
DRAG = r"""
((dx) => {
  const sash = document.getElementById('sash');
  const r = sash.getBoundingClientRect();
  const cx = r.x + r.width / 2, cy = r.y + 100;
  const mk = (t, x, y) => sash.dispatchEvent(new PointerEvent(t, {
      bubbles: true, clientX: x, clientY: y, button: 0, pointerId: 1, isPrimary: true}));
  mk('pointerdown', cx, cy);
  for (let i = 1; i <= 6; i++) mk('pointermove', cx + dx * i / 6, cy);
  mk('pointerup', cx + dx, cy);
})
"""
W_ = "Math.round(document.querySelector('.sidebar').getBoundingClientRect().width)"
VAR = "getComputedStyle(document.documentElement).getPropertyValue('--side-w').trim()"
# Panel probes. The panel is opened by CLICKING the real toggle rather than poking state, so this
# exercises the same bridge path a user does (set_panel_open -> _call -> settings -> disk).
# Its sash is MIRRORED: dragging LEFT widens the right-hand column, hence a negative dx.
PANEL_OPEN = r"""
(() => { document.getElementById('panelBtn').click(); })
"""
PANEL_DRAG = r"""
((dx) => {
  const sash = document.getElementById('panelSash');
  const r = sash.getBoundingClientRect();
  const cx = r.x + r.width / 2, cy = r.y + 140;
  const mk = (t, x, y) => sash.dispatchEvent(new PointerEvent(t, {
      bubbles: true, clientX: x, clientY: y, button: 0, pointerId: 3, isPrimary: true}));
  mk('pointerdown', cx, cy);
  for (let i = 1; i <= 6; i++) mk('pointermove', cx + dx * i / 6, cy);
  mk('pointerup', cx + dx, cy);
})
"""
PANEL_TAB = r"""
(() => { document.querySelector('#panelTabs .p-tab[data-tab="diff"]').click(); })
"""
PW_ = "Math.round(document.getElementById('panel').getBoundingClientRect().width)"
PVAR = "getComputedStyle(document.documentElement).getPropertyValue('--panel-w').trim()"
POPEN = "!document.getElementById('panel').classList.contains('hidden')"
PTAB = "String(S.panel_tab)"


def main(prof: pathlib.Path, mode: str) -> dict:
    R: dict = {}
    # __file__ is absent under `python -c`; use the launcher's cwd so the app modules import.
    here = pathlib.Path.cwd()
    if not (here / "web_main.py").exists():
        here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))

    import deskpilot as A
    A.SETTINGS_FILE = prof / "deskpilot_settings.json"
    A.CHATS_FILE = prof / "deskpilot_chats.json"
    A.DATA_DIR, A.GEN_DIR = prof, prof / "generated_images"
    import web_main
    import webview

    w = web_main.WebApp()

    def disk():
        try:
            return json.loads((prof / "deskpilot_settings.json")
                              .read_text(encoding="utf-8")).get("sidebar_width")
        except Exception as e:
            return "ERR " + str(e)[:80]
    def diskk(key):
        """Read ONE settings key straight off disk, not from app memory. The whole point of this
        harness is that the file is what a relaunch will read."""
        try:
            return json.loads((prof / "deskpilot_settings.json")
                              .read_text(encoding="utf-8")).get(key)
        except Exception as e:
            return "ERR " + str(e)[:80]

    def probe(win):
        try:
            time.sleep(2.5)
            R["bootWidth"] = win.evaluate_js(W_)
            R["bootVar"] = win.evaluate_js(VAR)
            R["bootS"] = win.evaluate_js("S.sidebar_width")
            R["panelOpenAtBoot"] = win.evaluate_js(POPEN)
            R["panelBootWidth"] = win.evaluate_js(PW_)
            R["panelBootVar"] = win.evaluate_js(PVAR)
            R["panelBootTab"] = win.evaluate_js(PTAB)
            R["diskPanelOpenAtBoot"] = diskk("panel_open")
            R["diskPanelWidthAtBoot"] = diskk("panel_width")
            R["diskPanelTabAtBoot"] = diskk("panel_tab")
            R["diskAtBoot"] = disk()
            if mode == "drag":
                win.evaluate_js(DRAG + "(-260)")
                time.sleep(1.2)
                R["draggedWidth"] = win.evaluate_js(W_)
                R["diskAfterDrag"] = disk()
                # Open the panel through its real toggle, drag its sash, switch its tab. All three
                # must survive on_close() AND a fresh process - on_close is where the sidebar width
                # used to die, and it still writes sidebar_width today.
                win.evaluate_js(PANEL_OPEN + "()")
                time.sleep(0.8)
                R["panelOpened"] = win.evaluate_js(POPEN)
                R["diskPanelOpenAfterClick"] = diskk("panel_open")
                win.evaluate_js(PANEL_DRAG + "(-200)")
                time.sleep(1.2)
                R["panelDraggedWidth"] = win.evaluate_js(PW_)
                R["diskPanelWidthAfterDrag"] = diskk("panel_width")
                win.evaluate_js(PANEL_TAB + "()")
                time.sleep(0.8)
                R["panelTabAfterClick"] = win.evaluate_js(PTAB)
                R["diskPanelTabAfterClick"] = diskk("panel_tab")
                # Close through the SAME path the title-bar X uses: events.closing ->
                # remember_geometry() -> w.on_close() -> DeskpilotApp.on_close(). Calling
                # win.destroy() here skips all of it, which is exactly why an earlier version of
                # this harness reported success while the close handler was clobbering the width.
                w.on_close()
        except Exception as e:
            R["error"] = type(e).__name__ + ": " + str(e)[:300]
        finally:
            try:
                win.destroy()
            except Exception:
                pass

    def watchdog():
        time.sleep(90)
        os._exit(3)

    threading.Thread(target=watchdog, daemon=True).start()
    win = webview.create_window("restart", html=web_main.UI_HTML.read_text(encoding="utf-8"),
                                js_api=web_main.Api(w), width=1400, height=900, hidden=True)
    win.events.loaded += lambda: threading.Thread(target=probe, args=(win,),
                                                  daemon=True).start()
    try:
        webview.start()
    except Exception as e:
        R["runerror"] = type(e).__name__ + ": " + str(e)[:200]
    return R


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    print("RESULT " + json.dumps(main(pathlib.Path(sys.argv[1]),
                                      sys.argv[2] if len(sys.argv) > 2 else "boot")))
