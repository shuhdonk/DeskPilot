"""Remember logical window bounds independently of the main window's Tk geometry."""
import ctypes
import json
import os
import threading
from pathlib import Path

import deskpilot as app

LOCK = threading.RLock()


def scale():
    try:
        return ctypes.windll.user32.GetDpiForSystem()/96 or 1
    except Exception:
        return 1


def visible(x,y,width):
    if min(x,y)<-15000:
        return False
    if os.name=="nt":
        from ctypes import wintypes
        f=ctypes.windll.user32.MonitorFromPoint
        f.argtypes,f.restype=[wintypes.POINT,wintypes.DWORD],ctypes.c_void_p
        factor=scale()
        return bool(f(wintypes.POINT(round((x+min(width//2,200))*factor),round((y+12)*factor)),0))
    return True


def read():
    path=Path(app.CHATS_FILE).parent/"window_layout.json"
    try:
        data=json.loads(path.read_text("utf8"))
        return path,data if isinstance(data,dict) else {}
    except (OSError,ValueError):
        return path,{}


def options(key,width,height):
    with LOCK:
        try:
            saved=read()[1][key]
            x,y,w,h=[int(saved[k]) for k in ("x","y","width","height")]
            if 300<=w<=32000 and 250<=h<=32000 and visible(x,y,w):
                return dict(width=w,height=h,x=x,y=y,maximized=bool(saved.get("maximized")))
        except Exception:
            pass
    return dict(width=width,height=height)


class Tracker:
    def __init__(self,win,key,initial):
        self.win=win
        self.key=key
        self.last=initial.copy() if "x" in initial else {}
        self.full=False
        self.closed=False
        self.maximized=initial.get("maximized",False)
        self.minimized=False
        self.timer=None
        self.offset=(0,0)
        win._desk_layout=self
        win.events.loaded+=self.loaded
        win.events.resized+=self.schedule
        win.events.moved+=self.schedule
        win.events.maximized+=self.maximum
        win.events.minimized+=self.minimum
        win.events.restored+=self.restore
        win.events.closing+=self.save
        win.events.closed+=self.close

    def loaded(self,*_):
        if os.name!="nt" and self.last and not self.maximized:
            dx,dy=self.win.x-self.last["x"],self.win.y-self.last["y"]
            if abs(dx)<60 and abs(dy)<100:
                self.offset=dx,dy
        self.schedule()

    def maximum(self,*_):
        if not self.full:
            self.maximized=True
            self.schedule()

    def minimum(self,*_):
        self.minimized=True

    def restore(self,*_):
        self.minimized=False
        if not self.full:
            self.maximized=False
            self.schedule()

    def schedule(self,*_):
        if self.closed or self.full:
            return
        with LOCK:
            if self.timer:
                self.timer.cancel()
            self.timer=threading.Timer(.35,self.save)
            self.timer.daemon=True
            self.timer.start()

    def save(self,*_):
        if self.closed or self.full:
            return
        try:
            win=self.win
            native=getattr(win,"native",None)
            state=str(getattr(native,"WindowState",""))
            if getattr(native,"is_fullscreen",False) or "Minimized" in state or (not state and self.minimized):
                return
            maximized="Maximized" in state if state else self.maximized
            if maximized and hasattr(native,"RestoreBounds"):
                rect=native.RestoreBounds
                factor=scale()
                x,y,w,h=(round(n/factor) for n in (rect.X,rect.Y,rect.Width,rect.Height))
            elif maximized and self.last:
                x,y,w,h=(self.last[k] for k in ("x","y","width","height"))
            else:
                x,y=int(win.x)-self.offset[0],int(win.y)-self.offset[1]
                w,h=int(win.width),int(win.height)
            if w<300 or h<250 or not visible(x,y,w):
                return
            item=dict(x=x,y=y,width=w,height=h,maximized=maximized)
            with LOCK:
                if self.closed or self.full or item==self.last:
                    return
                path,data=read()
                data[self.key]=item
                app._atomic_write(path,json.dumps(data),keep_bak=False)
                self.last=item
        except Exception as exc:
            print("Window placement unavailable:",exc)

    def fullscreen(self):
        if not self.full:
            self.save()
            self.full=True
            try:
                self.win.toggle_fullscreen()
            except Exception:
                self.full=False
                raise
        else:
            self.win.toggle_fullscreen()
            self.full=False
            if self.last.get("maximized"):
                self.win.maximize()
            self.schedule()

    def close(self,*_):
        self.closed=True
        if self.timer:
            self.timer.cancel()


def create(factory,key,width,height,**kwargs):
    opts=options(key,width,height)
    win=factory(**kwargs,**opts)
    Tracker(win,key,opts)
    return win
