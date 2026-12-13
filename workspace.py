"""Desktop profiles, local resource readings and on-demand server checks."""
import os
import subprocess
import time
from pathlib import Path

import deskpilot as app

def resources():
    import psutil
    ram=psutil.virtual_memory()
    result=dict(cpu=psutil.cpu_percent(interval=.15),ram=ram.percent,
                used=round((ram.total-ram.available)/2**30,1),total=round(ram.total/2**30,1),gpus=[])
    # Only use system installations. Missing or unsupported values stay unknown.
    paths=[Path("/usr/bin/nvidia-smi"),Path("/usr/local/bin/nvidia-smi")]
    if os.name=="nt":
        paths=[Path(os.environ["SystemRoot"])/"System32/nvidia-smi.exe",
               Path(os.environ["ProgramFiles"])/"NVIDIA Corporation/NVSMI/nvidia-smi.exe"]
    def number(s):
        try:
            return int(s)
        except (TypeError,ValueError):
            return None
    for p in paths:
        if not p.is_file():
            continue
        try:
            output=subprocess.check_output([str(p),"--query-gpu=name,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits"],timeout=3,stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),text=True)
            for line in output.splitlines():
                name,load,used,total=line.rsplit(",",3)
                result["gpus"].append(dict(name=name,load=number(load),used=number(used),total=number(total)))
            break
        except (OSError,ValueError,subprocess.SubprocessError):
            continue
    if os.name!="nt":
        for card in Path("/sys/class/drm").glob("card[0-9]*"):
            device=card/"device"
            if "-" in card.name or not (device/"gpu_busy_percent").exists():
                continue
            def read(key):
                try:
                    return int((device/key).read_text())
                except (ValueError,OSError):
                    return None
            def mib(key):
                n=read(key)
                return n//2**20 if n is not None else None
            result["gpus"].append(dict(name=card.name,load=read("gpu_busy_percent"),
                used=mib("mem_info_vram_used"),total=mib("mem_info_vram_total")))
    return result


def health(api):
    def connection():
        return tuple(api.w.settings.get(k,"") for k in ("server_url","api_key","model_name"))
    before=api._call(connection)
    url,key,model=before
    errors={}
    start=time.monotonic()
    models=app.fetch_model_info(url,key,timeout=5,errors=errors)
    elapsed=round((time.monotonic()-start)*1000)
    if before!=api._call(connection):
        return dict(status="Connection changed. Check again.")
    if errors:
        return dict(status="Model list unavailable" if url else "No server selected",model=model,ms=elapsed)
    listed=any(m.get("id")==model for m in models)
    return dict(status="Online · "+("model listed" if listed else "model not listed"),model=model,ms=elapsed)


def profiles(w,action,data,clamp_tab,clamp_width):
    saved=dict(w.settings.get("workspace_profiles") or {})
    name=str(data.get("name","")).strip()
    if action=="list":
        return dict(profiles=saved)
    if action in ("save","remove","apply") and (not name or len(name)>60):
        raise ValueError("Enter a profile name up to 60 characters.")
    updates={}
    if action=="save":
        if name in saved and not data.get("replace"):
            raise ValueError("That name is in use. Choose Update on the saved profile.")
        if len(saved)>=60 and name not in saved:
            raise ValueError("Remove a profile before adding another.")
        appearance=w.settings.get("desktop_appearance",{})
        look={k:appearance[k] for k in ("order","hidden","fixed","layout","theme","accent","classic","advanced") if k in appearance}
        look["theme"]=look.get("theme") or data.get("theme","dark")
        if look["theme"] not in ("dark","light","midnight","oled","nord"):
            look["theme"]="dark"
        saved[name]=dict(appearance=look,sidebar_width=w.settings.get("sidebar_width",246),
            sidebar_collapsed=not getattr(w,"_sidebar_visible",True),panel_open=bool(w.settings.get("panel_open")),
            panel_tab=clamp_tab(w.settings.get("panel_tab")),
            panel_width=clamp_width(w.settings.get("panel_width")),
            tools_strip_collapsed=bool(w.settings.get("tools_strip_collapsed")),
            inspector_left=bool(w.settings.get("inspector_left")),wide_inspector=bool(data.get("wide")))
    elif action=="remove":
        saved.pop(name,None)
    elif action=="wide":
        updates["wide_inspector"]=bool(data.get("wide"))
    elif action=="position":
        updates["inspector_left"]=bool(data.get("left"))
    elif action=="apply" and name in saved:
        current=saved[name]
        updates={k:current[k] for k in ("sidebar_width","sidebar_collapsed","panel_open","panel_tab",
                 "panel_width","tools_strip_collapsed","inspector_left","wide_inspector")}
        updates["desktop_appearance"]={**w.settings.get("desktop_appearance",{}),**current["appearance"]}
    else:
        raise ValueError("Workspace unavailable.")
    updates["workspace_profiles"]=saved
    if not app.save_settings(dict(w.settings,**updates)):
        raise ValueError("Could not save your workspace.")
    w.settings.update(updates)
    if "sidebar_collapsed" in updates:
        w._set_sidebar_visible(not updates["sidebar_collapsed"],save=False)
    w._chrome_dirty=True
    return dict(profiles=saved,appearance=updates.get("desktop_appearance"))
