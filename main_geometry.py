"""Native desktop window coordinates and DPI conversion."""
import re
from typing import Any
import deskpilot as app

def _split_geometry(geo: str) -> tuple:
    m = re.match(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", geo or "")
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    m = re.match(r"(\d+)x(\d+)", geo or "")
    if m:
        return int(m.group(1)), int(m.group(2)), 100, 100
    return 1280, 800, 100, 100


def _geometry_string(logical: tuple, scale: float, requested: tuple) -> str:
    """Device-pixel geometry string, from what the window reports now.

    `logical` is (width, height, x, y) as pywebview reports them; `requested` is the DEVICE
    geometry we asked create_window for. When the window has not been resized or moved, the
    original device values are written back VERBATIM: converting device -> logical -> device
    truncates in both directions, so a naive round trip loses a pixel per launch (2082 ->
    2081 -> 2080) and the window creeps toward the origin. Skipping the conversion when
    nothing changed makes the common case exactly stable, and only a real resize pays for it.
    """
    want = tuple(int(v / scale) for v in requested)
    got = tuple(int(v) for v in logical)
    # Tolerance, not equality: if the window manager reports a constant small offset from what
    # we asked for (decorations, rounding), strict equality would never take the verbatim path
    # and the 1px/launch creep would be back. A real user resize is tens of pixels, so it is
    # still detected; a few px of slop on a drag is not worth losing stability for.
    if all(abs(a - b) <= 6 for a, b in zip(got, want)):
        return "%dx%d%+d%+d" % tuple(int(v) for v in requested)
    return "%dx%d%+d%+d" % tuple(int(v * scale) for v in got)


def _on_a_screen(width: int, left: int, top: int) -> tuple:
    """(left, top), or (100, 100) when the title bar would be on no monitor (one was unplugged).
    Windows only: Linux window managers do this themselves."""
    try:
        import ctypes
        from ctypes import wintypes
        f = ctypes.windll.user32.MonitorFromPoint
        f.argtypes, f.restype = [wintypes.POINT, wintypes.DWORD], ctypes.c_void_p
        if not f(wintypes.POINT(int(left + width / 2), int(top + 20)), 0):
            return 100, 100
    except Exception:
        pass
    return left, top


def remember_geometry(w: Any, win: Any, scale: float, requested: tuple, drift: Any = (0, 0)) -> None:
    """Store device pixels, using the SAME scale create_window divided by.

    The old code read getattr(win, "scale", 1.0). webview.Window has no `scale` property
    (width/x are plain gui.get_size()/get_position()), so that was a constant 1.0 while the
    load side divided by the real DPI scale - not an inverse pair. Each launch therefore
    shrank the window by that factor (2082 -> 1885 -> 1707 at 106 DPI) and slid it toward
    the origin, which is what "position/size is never saved" looked like: it WAS saved,
    then re-read at the wrong scale.

    v1.2.155: and then on_close() wrote root.geometry() over it - the shim's copy from startup - so
    nothing was ever kept. The shim is told too, like the sidebar's width."""
    try:
        now = (int(win.width), int(win.height), int(win.x) - drift[0], int(win.y) - drift[1])
        if now[0] < 500 or now[1] < 300 or min(now[2:]) < -15000:
            return                      # closed while minimized: Windows reports a tiny parked window
        geo = _geometry_string(now, scale, requested)
        w.settings["window_geometry"] = geo
        w.root.geometry(geo)
        app.save_settings(w.settings)
    except Exception:
        pass


