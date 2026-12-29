"""Project development window and its independent preview. No changes to process cwd."""
import difflib
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import webview
from web_dialogs import EditClipboard, with_edit_menu, with_font
import deskpilot as app
import project_hub as hub
import game_studio
import window_layout

LIMIT = 512000
LOCK = threading.RLock()
DOCS = {"README":"README.md", "Installation":"INSTALL.md", "API":"API.md", "Usage":"USAGE.md",
        "Changelog":"CHANGELOG.md", "Release notes":"RELEASE_NOTES.md"}
HOOK = r"""<script>(() => {
 const report=(level,args)=>{
  try{parent.postMessage({deskConsole:1,level,text:args.map(a=>{
   try{return typeof a==="string"?a:JSON.stringify(a)}catch{return String(a)}
  }).join(" ").slice(0,4000)},"*")}catch{}
 };
 for(const level of ["log","debug","warn","info","error"]){
  const native=console[level].bind(console);
  console[level]=(...a)=>{native(...a);report(level,a)}
 }
 addEventListener("error",e=>report("error",[e.message||"Could not load",e.filename||e.target?.src||e.target?.href||"",e.lineno||"",e.error?.stack||""]),true);
 addEventListener("unhandledrejection",e=>report("error",[e.reason?.stack||String(e.reason)]));
})();</script>"""


def public(path):
    return (not any(x.startswith(".") or x in {"node_modules","venv","__pycache__","backups","checkpoints"}
                    for x in path.parts)
            and path.suffix.lower() not in {".pem",".key",".pfx",".env",".bak",".db",".sqlite",".log",".pyc"}
            and path.name.lower() not in {"deskpilot_settings.json","deskpilot_chats.json","credentials.json","secrets.json"})


def content(root, name, missing=False):
    path = hub.child(root, name)
    if not public(path.relative_to(root)):
        raise ValueError("Choose a visible project source file.")
    if missing and not path.exists():
        return dict(text="", revision="new")
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("Choose a text file up to 500 KB.")
    data = path.read_bytes()
    if b"\0" in data:
        raise ValueError("Binary file. Choose a text file.")
    return dict(text=data.decode("utf-8-sig").replace("\r\n","\n"), revision=hashlib.sha256(data).hexdigest(),
                crlf=b"\r\n" in data, bom=data.startswith(b"\xef\xbb\xbf"))


def signature(root):
    h = hashlib.sha256()
    for f in hub.walk(root):
        if f is None:
            break
        try:
            stat = f.stat()
            h.update(str((f,stat.st_mtime_ns,stat.st_size)).encode("utf-8","replace"))
        except OSError:
            continue
    return h.hexdigest()


class Preview:
    def __init__(self, root):
        prefix = "/" + secrets.token_urlsafe(24) + "/"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_GET(self):
                try:
                    url = unquote(urlsplit(self.path).path)
                    if not url.startswith(prefix):
                        return self.send_error(404)
                    path = hub.child(root,url[len(prefix):])
                    if path.is_dir():
                        path = hub.child(root,str(path/"index.html"))
                    if not public(path.relative_to(root)) or not path.is_file():
                        return self.send_error(404)
                    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                    if path.suffix.lower() in (".js",".mjs"):
                        mime = "text/javascript"
                    if path.suffix.lower() in (".html",".htm"):
                        html = path.read_text("utf-8-sig",errors="replace")
                        tag = re.match(r"\s*<!doctype[^>]*>",html,re.I)
                        at = tag.end() if tag else 0
                        value = (html[:at]+HOOK+game_studio.HOOK+html[at:]).encode()
                        mime = "text/html; charset=utf-8"
                    else:
                        value = None
                    self.send_response(200)
                    self.send_header("Access-Control-Allow-Origin","*")
                    self.send_header("Referrer-Policy","no-referrer")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Type",mime)
                    self.send_header("Content-Length",str(len(value) if value is not None else path.stat().st_size))
                    self.end_headers()
                    if value is not None:
                        self.wfile.write(value)
                    else:
                        with path.open("rb") as f:
                            shutil.copyfileobj(f,self.wfile)
                except (OSError,ValueError):
                    try:
                        self.send_error(404)
                    except OSError:
                        pass
        self.server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.url = "http://127.0.0.1:%d%s" % (self.server.server_port,prefix)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def chunks(old,new):
    a,b=old.splitlines(True),new.splitlines(True)
    if len(a)+len(b)>30000:
        raise ValueError("Compare supports 30,000 lines combined.")
    result=[]
    for op,i,j,k,l in difflib.SequenceMatcher(None,a,b).get_opcodes():
        result.append(dict(op=op, left=i+1, right=k+1, before="".join(a[i:j]), after="".join(b[k:l])))
    return result


def run(root, argv, timeout=15):
    r=subprocess.run(argv,cwd=str(root),capture_output=True,timeout=timeout,
                     creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),env=app._child_env())
    if r.returncode:
        raise ValueError((r.stderr or r.stdout).decode("utf-8","replace")[:1200] or "Command failed.")
    return r.stdout.decode("utf-8","replace")[:150000]


def git(root,*args):
    return run(root,["git","--no-pager",*args])


def repository(root):
    if Path(git(root,"rev-parse","--show-toplevel").strip()).resolve()!=root:
        raise ValueError("Select the repository root as the project folder.")


def environment(root):
    for folder in (".venv","venv"):
        python=root/folder/("Scripts/python.exe" if os.name=="nt" else "bin/python")
        if python.is_file():
            return str(python)
    return "python" if os.name=="nt" else "python3"


def dependencies(root):
    result=[]
    if (root/"requirements.txt").is_file():
        req=content(root,"requirements.txt")["text"]
        names=[re.split(r"[\s=~!<>\[;@]",s.strip())[0] for s in req.splitlines()
               if re.match(r"^[\w]",s.strip())]
        norm=lambda s:re.sub("[-_.]+","-",s.lower())
        try:
            packages=json.loads(run(root,[environment(root),"-I","-m","pip","list","--format=json","--disable-pip-version-check"]))
            found={norm(item["name"]) for item in packages}
            missing=[n for n in names if norm(n) not in found]
            note="Checks installed names only. Versions and environment markers may differ."
        except (ValueError,OSError,subprocess.TimeoutExpired):
            missing=[]
            note="Could not inspect pip in the project environment."
        result.append(dict(kind="Python",count=len(names),missing=missing,note=note))
    if (root/"package.json").is_file():
        pkg=json.loads(content(root,"package.json")["text"])
        names={**pkg.get("dependencies",{}),**pkg.get("devDependencies",{})}
        result.append(dict(kind="Node",count=len(names),missing=[n for n in names if not
                     (root/"node_modules"/n/"package.json").is_file()],note="Checks local node_modules."))
    return result


def archive(root,version):
    if not re.fullmatch(r"[0-9][a-zA-Z0-9._-]{0,50}",version):
        raise ValueError("Enter a release version such as 1.0.0.")
    files=[]
    for path in hub.walk(root):
        if path is None:
            raise ValueError("Too many files for the built-in ZIP. Use the project package command.")
        rel=path.relative_to(root)
        if public(rel) and "releases" not in rel.parts and path.suffix.lower()!=".zip":
            files.append(rel)
    if not files:
        raise ValueError("No packageable files found.")
    dest=hub.child(root,"releases")
    dest.mkdir(exist_ok=True)
    target=dest/(root.name+"-"+version+".zip")
    with zipfile.ZipFile(target,"x",zipfile.ZIP_DEFLATED) as out:
        for rel in files:
            out.write(hub.child(root,rel),rel.as_posix())
    with zipfile.ZipFile(target) as check:
        if check.testzip():
            raise ValueError("Archive verification failed.")
    return dict(path=str(target),count=len(files))


def last_changes(w,root):
    rows={}
    for turn in reversed((w.current_chat() or {}).get("checkpoints",[])):
        for entry in turn.get("files",[]):
            try:
                target=Path(entry["path"]).resolve()
                rel=target.relative_to(root).as_posix()
                if rel in rows or entry.get("skipped") or not public(Path(rel)):
                    continue
                old=""
                if entry.get("existed"):
                    cp=Path(entry["cp"])
                    if cp.stat().st_size>LIMIT:
                        continue
                    old=cp.read_text("utf-8-sig")
                if "\0" not in old:
                    rows[rel]=old
            except (KeyError,ValueError,OSError):
                continue
        if rows:
            break
    return rows


class Workbench(EditClipboard):
    def __init__(self,main,p,rel,ui):
        self._main=main
        self._w=main.w
        self._root=hub.directory(p)
        self._project=p["name"]
        self._profile=p
        self._rel=rel
        self._ui=ui
        self._preview=None
        self._terminal=None
        self._previous={}
        self._child=None
        self._closed=False
        self._dirty=False

    def _linked(self):
        w=self._w
        if app.chat_project(w.current_chat())!=self._project or not w.current_chat_id:
            raise ValueError("Select a chat linked to "+self._project+" in DeskPilot.")
        return w.current_chat_id

    def _allowed(self,*tools):
        cid=self._linked()
        w=self._w
        if w._tools_off_snapshot() is not None or any(w._tool_chip_state(k)=="off" or w._perm_get(k)=="off" for k in tools):
            raise ValueError("This action is disabled by tool permissions or the current chat mode.")
        return cid

    def _confirm(self,title,text):
        if not self._win.create_confirmation_dialog(title,text):
            raise ValueError("Cancelled.")

    def _start(self,command,argv,interactive=False):
        cid=self._allowed("run_shell","run_background")
        self._confirm("Start interactive shell?" if interactive else "Run in project?",
                      str(self._root)+"\n\n"+command)
        if self._allowed("run_shell","run_background")!=cid:
            raise ValueError("Chat changed.")
        result=self._w._bg_spawn(command,argv,None,str(self._root),owner=cid,interactive=interactive)
        if interactive and result.get("ok"):
            self._terminal=result["id"]
        return result

    def _changes(self):
        base=dict(self._previous)
        if app.chat_project(self._w.current_chat())==self._project:
            base={**last_changes(self._w,self._root),**base}
        edits={}
        for name,old in base.items():
            try:
                now=content(self._root,name,True)
                if now["text"]!=old:
                    edits[name]=(old,now)
            except (ValueError,OSError):
                pass
        return edits

    def _endpoint(self,review):
        """The main model, or for a review the last reviewer that answers over a connection."""
        rows=[r for r in app.review_endpoints(self._w.settings)[0] if r["url"]] if review else []
        return rows[-1] if rows else app.resolve_agent_endpoint(self._w.settings,"")

    def _complete(self,prompt,review=False):
        self._linked()
        ep=self._endpoint(review)
        if not ep["model"]:
            raise ValueError("Configure a model in Settings.")
        self._confirm("Send to "+ep["model"]+"?",prompt[:1400]+("\n… (%d characters total)"%len(prompt) if len(prompt)>1400 else ""))
        client=self._w._helper_client(dict(ep,name=ep["pick"])) if ep.get("pick","main")!="main" else self._w._client_for(ep["url"],ep["key"])
        if not client:
            raise ValueError("Model not available.")
        res=client.with_options(timeout=120,max_retries=0).chat.completions.create(
            model=ep["model"],messages=[{"role":"user","content":prompt}],stream=False)
        text=(res.choices[0].message.content or "").strip()
        if not text:
            raise ValueError("The model returned no text.")
        return re.sub(r"^```[^\n]*\n([\s\S]*?)\n```$",r"\1",text)

    def _write(self,d):
        rel=d["path"]
        value=d["text"]
        if len(value.encode())>LIMIT or "\0" in value:
            raise ValueError("Save supports text up to 500 KB.")
        path=hub.child(self._root,rel)
        with LOCK:
            now=content(self._root,rel,True)
            if now["revision"]!=d["revision"]:
                raise ValueError("File changed on disk. Copy your edits and reopen the file.")
            if now.get("crlf"):
                value=value.replace("\r\n","\n").replace("\n","\r\n")
            if now.get("bom"):
                value="\ufeff"+value
            import recovery
            with recovery.LOCK:
                profile=hub.read(self._project)
                if hub.directory(profile)!=self._root:
                    raise ValueError("Project folder changed. Reopen Develop.")
                cid=self._w.current_chat_id if app.chat_project(self._w.current_chat())==self._project else ""
                try:
                    recovery.capture(self._w,profile,"Before save · "+rel[:96],"auto",cid)
                except (OSError,ValueError) as exc:
                    self._confirm("Save without a restore point?", str(exc)+"\n\nSave "+rel+" anyway?")
                if content(self._root,rel,True)["revision"]!=d["revision"]:
                    raise ValueError("File changed during backup. Reopen it before saving.")
                app._atomic_write(path,value,keep_bak=False)
            self._previous[rel]=now["text"]
            return content(self._root,rel)

    def _close(self):
        self._closed=True
        if self._child:
            self._child.destroy()
        if self._terminal:
            self._w._bg_kill(self._terminal)
        if self._preview:
            self._preview.close()

    def request(self,action,data):
        try:
            if self._closed:
                raise ValueError("Window closed.")
            p=hub.read(self._project)
            if not p or hub.directory(p)!=self._root:
                raise ValueError("Project folder changed. Reopen Develop.")
            return self._dispatch(action,data,p)
        except Exception as exc:
            return {"error":str(exc)[:1400]}

    def _dispatch(self,a,d,p):
        root=self._root
        w=self._w
        if a.startswith("game_"):
            return game_studio.dispatch(self,a[5:],d)
        if a=="init":
            return dict(name=self._project,folder=str(root),path=self._rel,reviewer=self._endpoint(True)["model"],
                        commands={k:p[k] for k in hub.COMMANDS},docs=list(DOCS))
        if a=="tree":
            return hub.files(root,d.get("path",""))
        if a=="open":
            return content(root,d["path"])
        if a=="dirty":
            self._dirty=d["value"]
            return {}
        if a=="save":
            return self._write(d)
        if a=="diff":
            return {"parts":chunks(d["before"],d["after"])}
        if a=="changes":
            return {"paths":list(self._changes())}
        if a=="previous":
            old,now=self._changes()[d["path"]]
            return dict(now,old=old)
        if a=="watch":
            return dict(stamp=signature(root))
        if a=="preview":
            path=d["path"]
            if re.fullmatch(r"https?://(localhost|127\.0\.0\.1)(:\d+)?(/.*)?",path):
                return {"url":path}
            target=hub.child(root,path)
            if target.is_dir():
                target=hub.child(root,target/"index.html")
            if not target.is_file() or target.suffix.lower() not in (".html",".htm"):
                raise ValueError("Choose an HTML entry file or enter a running localhost URL.")
            with LOCK:
                if not self._preview:
                    self._preview=Preview(root)
            return {"url":self._preview.url+quote(target.relative_to(root).as_posix())}
        if a=="detach":
            url=self._dispatch("preview",d,p)["url"]
            if self._child:
                self._child.destroy()
            win=window_layout.create(webview.create_window,"preview:"+self._project,1000,760,title="Preview · "+self._project,html=self._ui.read_text("utf-8").replace(
                "<body>",'<body class="detached">',1),js_api=PreviewBridge(self,url,d),
                min_size=(345,320),text_select=True)
            self._child=win
            def gone(*_):
                if self._child is win:
                    self._child=None
            win.events.closed+=gone
            return {}
        if a=="draft":
            cid=self._linked()
            self._main.w._push_event("development",dict(cid=cid,text=d["text"][:50000]))
            w._win.restore()
            w._win.show()
            return {}
        if a=="review":
            changes=self._changes()
            selected=[name for name in d["paths"] if name in changes]
            if not selected:
                raise ValueError("Select changed files first.")
            diff="\n".join("".join(difflib.unified_diff(changes[name][0].splitlines(True),
                    changes[name][1]["text"].splitlines(True),name,name)) for name in selected)
            return dict(text=self._complete("Review these changes for correctness and regressions. Cite files and lines. Suggest tests.\n"+diff[:55000],True))
        if a=="generate":
            kind=d["kind"]
            name=DOCS[kind]
            now=content(root,name,True)
            prompt="Update "+name+" for "+self._project+". Return only Markdown. Do not invent facts. Preserve accurate existing material.\n"
            prompt+=json.dumps({k:p[k] for k in ("framework","language","run","build","test","package")})
            prompt+="\nVersion and details: "+d.get("notes","")[:4000]+"\nExisting document:\n"+now["text"][:20000]
            if d.get("path"):
                prompt+="\nSelected source "+d["path"]+"\n"+content(root,d["path"])["text"][:22000]
            return dict(now,path=name,proposal=self._complete(prompt)+"\n")
        if a=="repair":
            now=content(root,d["path"])
            if len(now["text"])>40000:
                raise ValueError("Choose a smaller source file for assisted repair.")
            prompt="Return only the complete corrected source for "+d["path"]+". Preserve unrelated behavior.\nFailure:\n"+d["output"][-12000:]+"\nSource:\n"+now["text"]
            return dict(now,path=d["path"],proposal=self._complete(prompt)+"\n")
        if a=="command":
            return hub.dispatch(self._main,"execute",dict(p,cid=self._linked(),kind=d["kind"],command=d["command"]))
        if a=="output":
            return self._main.panel_bg_output(d["id"])
        if a=="stop":
            return self._main.panel_bg_kill(d["id"])
        if a=="terminal":
            if self._terminal and self._w._bg_get(self._terminal) and self._w._bg_get(self._terminal).alive():
                return {"id":self._terminal}
            argv=[os.environ.get("ComSpec","cmd.exe"),"/D","/Q"] if os.name=="nt" else ["/bin/sh","-i"]
            return self._start("Interactive terminal · commands entered here run directly until stopped.",argv,True)
        if a=="input":
            cid=self._allowed("run_shell","run_background")
            job=w._bg_get(self._terminal)
            if not job or job.chat_id!=cid or not job.alive() or d["id"]!=self._terminal:
                raise ValueError("Start the terminal in this chat first.")
            job.proc.stdin.write((d["text"]+os.linesep).encode())
            job.proc.stdin.flush()
            return {}
        if a=="dependencies":
            return dict(rows=dependencies(root))
        if a=="install":
            if d["kind"]=="Python":
                argv=[environment(root),"-m","pip","install","-r","requirements.txt"]
            else:
                argv=[shutil.which("npm") or "npm","install"]
            return self._start(" ".join(argv),argv)
        if a=="git":
            repository(root)
            return dict(status=git(root,"status","--short","--branch"),branches=git(root,"branch","--list"),
                log=git(root,"log","-8","--oneline") if git(root,"branch","--list").strip() else "",
                unstaged=git(root,"diff","--no-ext-diff"),staged=git(root,"diff","--cached","--no-ext-diff"))
        if a=="stage":
            repository(root)
            self._allowed("run_shell")
            path=hub.child(root,d["path"])
            self._confirm("Stage this file?",str(path))
            git(root,"--literal-pathspecs","add","--",path.relative_to(root).as_posix())
            return {}
        if a=="commit":
            repository(root)
            self._allowed("run_shell")
            msg=d["message"].strip()
            if not msg:
                raise ValueError("Enter a commit message.")
            self._confirm("Commit staged changes?",msg+"\n\n"+git(root,"diff","--cached","--stat"))
            return dict(text=git(root,"commit","-m",msg))
        if a=="version":
            version=d["version"]
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[\w.-]+)?",version):
                raise ValueError("Use a version such as 1.2.3.")
            name="package.json" if (root/"package.json").is_file() else "VERSION"
            now=content(root,name,True)
            if name=="package.json":
                pkg=json.loads(now["text"])
                pkg["version"]=version
                proposal=json.dumps(pkg,indent=2,ensure_ascii=False)+"\n"
            else:
                proposal=version+"\n"
            return dict(now,path=name,proposal=proposal)
        if a=="zip":
            self._confirm("Create local source ZIP?",str(root)+"\nReview the contents before sharing. Includes visible project files except common build, data and dependency files.")
            return archive(root,d["version"])
        raise ValueError("Unknown development action.")


class PreviewBridge:
    def __init__(self,owner,url,options):
        self._owner,self._url,self._options=owner,url,options

    def request(self,action,data):
        if action=="init":
            return dict(url=self._url,**self._options)
        if action in ("watch","draft"):
            return self._owner.request(action,data)
        return {"error":"Open Develop for this action."}


def launch(main,profile,rel,ui,game=False,font=12):
    p=hub.required(profile)
    pops=main.__dict__.setdefault("_popouts",{})
    key="develop:"+p["name"]
    if key in pops:
        win=pops[key]
        if win._desk_layout.minimized:
            win.restore()
        win.show()
        if game:
            win.evaluate_js("window.gameOpen?.()")
        if rel:
            win.evaluate_js("window.openProjectFile("+json.dumps(rel)+")")
        return {"ok":True}
    api=Workbench(main,p,rel,ui)
    win=window_layout.create(webview.create_window,key,1340,875,title="Develop · "+p["name"],html=with_edit_menu(with_font(ui.read_text("utf-8"),font)).replace("<body>",'<body class="gameStart">' if game else "<body>",1),
                              js_api=api,min_size=(780,530),text_select=True)
    api._win=win
    pops[key]=win
    def closing(*_):
        if api._dirty and not main.w._closed:
            return win.create_confirmation_dialog("Discard unsaved changes?","Close the development window?")
    def gone(*_):
        pops.pop(key,None)
        api._close()
    win.events.closing+=closing
    win.events.closed+=gone
    return {"ok":True}
