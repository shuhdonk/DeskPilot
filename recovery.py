"""Content-addressed project history and restart state for the desktop app."""
import copy
import difflib
import hashlib
import json
import os
import re
import stat
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import deskpilot as app
import project_hub as hub

LOCK = threading.RLock()
EXCLUDED = {".git",".hg",".svn",".venv","venv","node_modules","__pycache__",".pytest_cache",
            ".mypy_cache",".cache",".next",".idea",".vs","target","dist","build","releases",
            "checkpoints","backups","project_profiles","deskpilot_settings.json","deskpilot_chats.json"}
MAX_FILE = 128 * 1024 * 1024
MAX_TREE = 2 * 1024 * 1024 * 1024


def base():
    return Path(app.CHATS_FILE).parent / "recovery"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, default):
    try:
        return json.loads(path.read_text("utf8"))
    except FileNotFoundError:
        return default


def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    app._atomic_write(path,json.dumps(data,ensure_ascii=False,separators=(",",":")),keep_bak=False)


def link(path):
    return path.is_symlink() or getattr(path,"is_junction",lambda:False)()


def skip(name):
    name=name.lower()
    return (name in EXCLUDED or name.startswith(".env") or
            name.endswith((".pyc",".tmp",".bak",".log",".key",".pem",".pfx")))


def target(root, name):
    parts=name.split("/")
    if not name or any(not s or s in (".","..") or "\\" in s or ":" in s or skip(s) for s in parts):
        raise ValueError("Invalid snapshot file name.")
    p=root
    for part in parts:
        p=p/part
        if link(p):
            raise ValueError("Cannot restore through a linked folder: "+name)
    if not p.resolve().is_relative_to(root) or p.resolve().is_relative_to(base().resolve()):
        raise ValueError("Choose a file in this project.")
    return p


def scan(root,store=None):
    files={}
    total=0
    if not root.is_dir() or root.is_relative_to(base().resolve()):
        raise ValueError("Project folder unavailable.")
    def failed(exc):
        raise exc
    for folder,dirs,names in os.walk(root,onerror=failed):
        parent=Path(folder)
        dirs[:]=sorted(n for n in dirs if not skip(n) and not link(parent/n) and
                      (parent/n).resolve()!=base().resolve())
        for name in sorted(names):
            path=parent/name
            if skip(name) or link(path) or not path.is_file():
                continue
            rel=path.relative_to(root).as_posix()
            if ":" in rel or "\\" in rel:
                raise ValueError("Unsupported project path: "+rel)
            info=path.stat()
            total+=info.st_size
            if info.st_size>MAX_FILE or total>MAX_TREE or len(files)>=30000:
                raise ValueError("Snapshot limit exceeded at "+rel+" (128 MiB/file, 2 GiB or 30,000 files).")
            data=path.read_bytes()
            if len(data)!=info.st_size or path.stat().st_mtime_ns!=info.st_mtime_ns:
                raise ValueError("File changed during capture. Retry: "+rel)
            sha=digest(data)
            files[rel]=[sha,len(data),stat.S_IMODE(info.st_mode)&0o777]
            if store:
                obj=store/"objects"/sha[:2]/sha
                if not obj.is_file() or digest(obj.read_bytes())!=sha:
                    obj.parent.mkdir(parents=True,exist_ok=True)
                    app._atomic_write_bytes(obj,data)
    return files


def object_data(store,record):
    sha=record[0]
    if not re.fullmatch("[0-9a-f]{64}",sha):
        raise ValueError("Invalid snapshot entry.")
    data=(store/"objects"/sha[:2]/sha).read_bytes()
    if digest(data)!=sha:
        raise ValueError("Snapshot data failed verification.")
    return data


def store_for(p,root):
    scope=str(hub.store())+"\n"+p["name"]+"\n"+os.path.normcase(str(root))
    return base()/"projects"/digest(scope.encode())


def index(store):
    return read(store/"timeline.json",{"working":"","items":[]})


def manifest(store, sid):
    if not re.fullmatch("[0-9a-f]{32}",sid):
        raise ValueError("Select a snapshot.")
    path=store/"manifests"/(sid+".json")
    data=read(path,None)
    if data is None:
        raise ValueError("Snapshot unavailable. Refresh the timeline.")
    return data


def capture(w,p,title,kind,cid):
    title=title.strip()
    if not title or len(title)>120:
        raise ValueError("Enter a snapshot name of 1–120 characters.")
    with LOCK:
        root=hub.directory(p)
        store=store_for(p,root)
        files=scan(root,store)
        timeline=index(store)
        sid=uuid.uuid4().hex
        chat=(w.chats.get("chats") or {}).get(cid,{})
        row=dict(id=sid,title=title,kind=kind,created=time.time(),count=len(files),
                 size=sum(f[1] for f in files.values()),cid=cid or "",
                 chat=chat.get("title",""),messages=len(chat.get("messages",[])))
        write(store/"manifests"/(sid+".json"),files)
        timeline["items"].insert(0,row)
        write(store/"timeline.json",timeline)
        return row


def fingerprint(files):
    return digest(json.dumps(files,sort_keys=True).encode())


def changes(a,b):
    return [{"path":name,"state":"Added" if name not in a else "Removed" if name not in b else "Modified"}
            for name in sorted(set(a)|set(b)) if a.get(name)!=b.get(name)]


def restore(w,p,sid,paths,expected,cid):
    root=hub.directory(p)
    store=store_for(p,root)
    if not paths or not isinstance(paths,list):
        raise ValueError("Select files to restore.")
    with LOCK:
        if w._busy:
            raise ValueError("Finish the current AI turn before restoring.")
        desired=manifest(store,sid)
        before=scan(root)
        if fingerprint(before)!=expected:
            raise ValueError("The project changed. Compare again before restoring.")
        allowed={row["path"] for row in changes(before,desired)}
        if len(set(paths))!=len(paths) or not set(paths)<=allowed:
            raise ValueError("The file selection changed. Compare again.")
        for name in paths:
            path=target(root,name)
            if path.exists() and not path.is_file():
                raise ValueError("A folder occupies "+name)
            if name in desired:
                object_data(store,desired[name])
        safety=capture(w,p,"Before restore · "+datetime.now().strftime("%Y-%m-%d %H:%M:%S"),"safety",cid)
        saved=manifest(store,safety["id"])
        if before!=saved:
            raise ValueError("Project changed during backup. Nothing restored.")
        def apply(name,source):
            path=target(root,name)
            if name in source:
                data=object_data(store,source[name])
                path.parent.mkdir(parents=True,exist_ok=True)
                app._atomic_write_bytes(path,data)
                if os.name!="nt":
                    path.chmod(source[name][2])
            elif path.is_file():
                path.unlink()
        done=[]
        try:
            for name in paths:
                path=target(root,name)
                if (digest(path.read_bytes()) if path.is_file() else None)!=(
                        before[name][0] if name in before else None):
                    raise ValueError("File changed during restore: "+name)
                done.append(name)
                apply(name,desired)
        except Exception as exc:
            failed=[]
            for name in reversed(done):
                try:
                    apply(name,saved)
                except Exception:
                    failed.append(name)
            if failed:
                raise ValueError("Rollback incomplete. Use the safety snapshot for "+", ".join(failed)) from exc
            raise
        return {"restored":len(done),"safety":safety["id"]}


def snapshots(w,action,d):
    p=hub.required(d)
    root=hub.directory(p)
    store=store_for(p,root)
    cid=w.current_chat_id if app.chat_project(w.current_chat())==p["name"] else ""
    with LOCK:
        if action=="snapshot_list":
            return index(store)
        if action=="snapshot_save":
            if w._busy:
                raise ValueError("Finish the current turn before taking a named snapshot.")
            return capture(w,p,d["title"],"named",cid)
        if action=="snapshot_mark":
            timeline=index(store)
            sid=d["id"]
            if sid and not any(x["id"]==sid for x in timeline["items"]):
                raise ValueError("Choose an existing snapshot.")
            timeline["working"]=sid
            write(store/"timeline.json",timeline)
            return {"ok":True}
        if action=="snapshot_restore":
            return restore(w,p,d["id"],d["paths"],d["expected"],cid)
        if action not in ("snapshot_compare","snapshot_diff"):
            raise ValueError("Unknown snapshot action.")
        left=d["left"]
        b=manifest(store,d["right"])
        if action=="snapshot_compare":
            a=manifest(store,left) if left else scan(root)
            return dict(rows=changes(a,b),expected=fingerprint(a))
        name=d["path"]
        a=manifest(store,left) if left else {}
        path=target(root,name) if not left else None
        if path and path.is_file() and path.stat().st_size>1000000:
            return {"diff":"File exceeds the 1 MB text preview limit."}
        old=(path.read_bytes() if path and path.is_file() else
             object_data(store,a[name]) if name in a else b"")
        new=object_data(store,b[name]) if name in b else b""
        if max(len(old),len(new))>1000000 or b"\0" in old+new:
            return {"diff":f"Binary or large file · {len(old):,} → {len(new):,} bytes"}
        diff="\n".join(difflib.unified_diff(old.decode("utf8","replace").splitlines(),
                     new.decode("utf8","replace").splitlines(),fromfile="Before · "+name,
                     tofile="After · "+name,lineterm=""))
        return {"diff":diff[:120000]+("\n… preview truncated" if len(diff)>120000 else "") if diff else
                "No text changes. File presence, permissions or line endings differ."}


def text_of(message):
    value=message.get("content","")
    if isinstance(value,list):
        return "\n".join(str(x.get("text","")) for x in value if isinstance(x,dict) and x.get("type")=="text")
    return str(value or "")


def history(chat):
    msgs=chat.get("messages",[])
    rows=[]
    for i,m in enumerate(msgs):
        if not isinstance(m,dict) or m.get("role") not in ("user","assistant") or m.get("teamauto") or m.get("tool_calls"):
            continue
        text=text_of(m).strip()
        if text:
            rows.append(dict(index=i,role=m["role"],text=text[:320]))
    return {"rows":rows,"revision":digest(json.dumps(msgs,default=str).encode()),"origin":chat.get("branch")}


def branch(w,d):
    cid=w.current_chat_id
    chat=w.current_chat()
    if not chat or cid!=d["cid"] or w._busy:
        raise ValueError("Select an idle conversation first.")
    info=history(chat)
    i=d["index"]
    if d["revision"]!=info["revision"] or i not in {x["index"] for x in info["rows"]}:
        raise ValueError("Conversation changed. Reopen Branch.")
    name=d["title"].strip() or "Branch · "+chat.get("title","Chat")
    new=uuid.uuid4().hex[:10]
    while new in w.chats["chats"]:
        new=uuid.uuid4().hex[:10]
    parent=chat["messages"][i]
    prompt=parent["role"]=="user"
    clone={k:copy.deepcopy(chat[k]) for k in ("project","temperature","thinking","studio","plan") if k in chat}
    clone.update(title=name[:120],created=datetime.now().isoformat(timespec="seconds"),
                 branch={"id":cid,"title":chat.get("title",""),"index":i},
                 messages=copy.deepcopy(chat["messages"][:i if prompt else i+1]))
    w.chats["chats"][new]=clone
    w.chats["order"].insert(0,new)
    if not app.save_chats(w.chats):
        w.chats["order"].remove(new)
        del w.chats["chats"][new]
        raise ValueError("Could not save the new conversation.")
    w._refresh_chat_list()
    w.load_chat(new,force=True)
    return {"id":new,"draft":text_of(parent) if prompt else ""}


class Session:
    """Journal pending work. A restart never executes commands or sends prompts."""
    def __init__(self,w):
        self.w=w
        self.lock=threading.RLock()
        self.path=base()/"session.json"
        self.timer=None
        self.closed=False
        self.active={}
        self.seen=set()
        self.last_seq=-1
        self.client=""
        self.error=""
        try:
            saved=read(self.path,{})
            if not isinstance(saved,dict):
                raise ValueError("Invalid session data.")
        except (ValueError,OSError) as exc:
            saved={}
            self.error=str(exc)
        self.previous=saved.get("current")
        self.cards=saved.get("cards",[])+list(saved.get("active",{}).values())
        self.drafts=saved.get("drafts",{})
        self.files=saved.get("files",{})
        self.recovered=False

    def resume(self):
        w=self.w
        valid=w.chats["chats"]
        self.drafts={k:v for k,v in self.drafts.items() if k in valid or not k}
        self.cards=[r for r in self.cards if r.get("cid") in valid]
        for cid,names in self.files.items():
            if cid in valid:
                paths=[Path(n) for n in names if Path(n).is_file()]
                if paths:
                    w._chat_drafts[cid]=("",paths)
        if self.previous in valid:
            w.load_chat(self.previous,force=True)
            self.recovered=True
        elif not self.previous and self.files.get(""):
            w._attachments=[Path(n) for n in self.files[""] if Path(n).is_file()]

    def boot(self):
        with self.lock:
            self.client=uuid.uuid4().hex
            self.last_seq=-1
            return dict(client=self.client,drafts=self.drafts,cards=self.cards,
                        resumed=self.recovered,error=self.error)

    def _save(self):
        with self.lock:
            if self.closed:
                return
            try:
                w=self.w
                valid=set(w.chats["chats"])|{""}
                current=w.current_chat_id or ""
                files={k:[str(x) for x in v[1]] for k,v in list(w._chat_drafts.items()) if v[1] and k in valid}
                if w._attachments:
                    files[current]=[str(x) for x in w._attachments]
                write(self.path,dict(current=current,files=files,active=self.active,
                     cards=[r for r in self.cards if r["cid"] in valid],
                     drafts={k:v for k,v in self.drafts.items() if k in valid}))
            except Exception as exc:
                self.error=str(exc)
                print("Session recovery:",exc)

    def queue(self):
        with self.lock:
            if self.closed or self.timer:
                return
            def flush():
                with self.lock:
                    self.timer=None
                    self._save()
            self.timer=threading.Timer(.3,flush)
            self.timer.daemon=True
            self.timer.start()

    def update(self,client,seq,drafts):
        with self.lock:
            if self.client==client and seq>self.last_seq and isinstance(drafts,dict) and not self.closed:
                self.drafts=drafts
                self.last_seq=seq
                self.queue()
            return {"ok":True}

    def close(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self._save()
            self.closed=True

    def track(self,key,cid,title,detail):
        if not cid:
            return
        with self.lock:
            self.active[key]=dict(id=uuid.uuid4().hex,cid=cid,title=title,
                                  detail=str(detail or "")[:20000],created=time.time())
            self._save()

    def finish(self,key):
        if key not in self.active:
            return
        with self.lock:
            self.active.pop(key,None)
            self._save()

    def review(self,rec):
        self.track("findings:"+str(rec.get("dir")),rec["cid"],"Pending review",
                   str(rec.get("section") or rec.get("said") or "")+"\nReport: "+str(rec.get("dir")))

    def dismiss(self,ident):
        with self.lock:
            self.cards=[r for r in self.cards if r["id"]!=ident]
            self._save()
        return {"ok":True}

    def start_turn(self,cid,tid):
        try:
            self.seen.clear()
            messages=self.w.chats["chats"].get(cid,{}).get("messages",[])
            prompt=next((text_of(m) for m in reversed(messages) if m.get("role")=="user"),"")
            self.track("turn:"+str(cid),cid,"AI turn interrupted",prompt)
        except Exception as exc:
            print("Recovery journal:",exc)

    def before_change(self,tool):
        try:
            w=self.w
            cid=w._run_chat_id
            name=w._run_project
            key=(cid,w._turn_ids.get(cid),name)
            if not name or key in self.seen:
                return
            p=hub.read(name)
            if not p:
                return
            self.seen.add(key)
            capture(w,p,"Before AI · "+tool.replace("_"," "),"auto",cid)
        except Exception as exc:
            self.w._push_event("toast",{"message":"Automatic snapshot unavailable: "+str(exc),"level":"warn"})
