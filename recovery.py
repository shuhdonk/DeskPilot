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


SOURCE = ['_scratch', '_archive', '_git', 'app/_scratch', 'app/_agents', 'app/_archive',
          'app/_outside_tmp', 'app/generated_images', 'app/deskpilot.py.pre-*',
          'app/deskpilot.py.bak-*', 'installer/output', 'installer/node_cache',
          'data/tool_output', 'data/playwright_output', 'Memory-Preview-?.?.[0-9]*',
          'Release-?.?.[0-9]*', 'GitHub-?.?.[0-9]*', 'DeskPilot-GitHub-*.zip']


def policy(store, p):
    defaults = SOURCE if p['name'].casefold() == 'deskpilot' else []
    return validate(read(store/'scope.json', defaults))


def validate(rules):
    if not isinstance(rules, list) or len(rules)>256:
        raise ValueError('Use at most 256 exclusion patterns.')
    for rule in rules:
        if not isinstance(rule,str) or len(rule)>300 or any(
                part in ('','.','..') or ':' in part or chr(92) in part for part in rule.split('/')):
            raise ValueError('Use relative paths separated by /, one per line.')
    return rules


def exclusion(name, rules):
    from fnmatch import fnmatchcase
    parts=name.casefold().split('/')
    for rule in rules:
        pattern=rule.casefold().split('/')
        if len(pattern)<=len(parts) and all(fnmatchcase(x,y) for x,y in zip(parts,pattern)):
            return rule


def stamp(path, info):
    # Windows st_ctime is creation time, not a change indicator. Require
    # NT change time as well as identity/size/mode/mtime; otherwise reread.
    change=info.st_ctime_ns
    if os.name=='nt':
        import ctypes as c, msvcrt
        change=0
        basic=(c.c_longlong*5)()
        with path.open('rb') as f:
            handle=c.c_void_p(msvcrt.get_osfhandle(f.fileno()))
            if c.windll.kernel32.GetFileInformationByHandleEx(handle,0,c.byref(basic),40):
                change=(basic[3]-116444736000000000)*100 if basic[3] else 0
    return [info.st_dev,info.st_ino,info.st_size,info.st_mode,info.st_mtime_ns,change]


def inventory(root, rules, report, preview=False):
    validate(rules)
    if not root.is_dir() or link(root) or root.resolve().is_relative_to(base().resolve()):
        raise ValueError('Project folder unavailable.')
    report.update(count=0,size=0,excluded={},errors=[])
    result={}
    private=base().resolve()
    def visit(parent):
        for path in sorted(parent.iterdir()):
            rel=path.relative_to(root).as_posix()
            reason='protected or generated' if skip(path.name) else exclusion(rel,rules)
            if not reason and (link(path) or path.resolve()==private):
                reason='link or private recovery store'
            if reason:
                report['excluded'][rel]=reason
                continue
            if ':' in rel or chr(92) in rel:
                raise ValueError('Unsupported project path: '+rel)
            info=path.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                visit(path)
                continue
            if not stat.S_ISREG(info.st_mode):
                report['excluded'][rel]='special file'
                continue
            report['size']+=info.st_size
            report['count']+=1
            for value,limit,what in [(info.st_size,MAX_FILE,'bytes/file'),(report['size'],MAX_TREE,'bytes/project'),(report['count'],30000,'files/project')]:
                if value>limit:
                    error=f'Snapshot limit exceeded at {rel}: {value:,} > {limit:,} {what}'
                    if not preview:
                        raise ValueError(error)
                    if not any(e.endswith(what) for e in report['errors']):
                        report['errors'].append(error)
            if not preview:
                result[rel]=stamp(path,info)
    try:
        visit(root)
    except Exception as exc:
        if not preview:
            raise
        report['errors'].append(str(exc))
    return result


def scan(root,store=None,rules=(),report=None,prior=None):
    if report is None:
        report={}
    start=time.perf_counter()
    report.update(read_files=0,read_bytes=0,reused=0,verified_bytes=0)
    meta=inventory(root,list(rules),report)
    files={}
    prior=prior or {}
    for rel,key in meta.items():
        path=root/rel
        old=prior.get('files',{}).get(rel)
        reusable=(store and old and key[1] and key[-1] and key[-1]%1000000000 and
                  key==prior.get('meta',{}).get(rel) and key[-1]<prior.get('started',0)-2000000000)
        def verified(record):
            try:
                report['verified_bytes']+=len(object_data(store,record))
                return True
            except (FileNotFoundError,ValueError):
                return False
        if reusable and verified(old):
            files[rel]=old
            report['reused']+=1
            continue
        target(root,rel)
        with path.open('rb') as f:
            data=f.read(MAX_FILE+1)
        report['read_files']+=1
        report['read_bytes']+=len(data)
        if len(data)!=key[2] or stamp(path,path.stat())!=key:
            raise ValueError('File changed during capture. Retry: '+rel)
        sha=digest(data)
        files[rel]=[sha,len(data),stat.S_IMODE(key[3])&0o777]
        if store:
            obj=store/'objects'/sha[:2]/sha
            if link(obj) or link(obj.parent) or link(obj.parent.parent):
                raise ValueError('Linked object path: '+rel)
            if verified(files[rel]):
                report['reused']+=1
            else:
                obj.parent.mkdir(parents=True,exist_ok=True)
                app._atomic_write_bytes(obj,data)
                if not verified(files[rel]):
                    raise ValueError('Object verification failed: '+rel)
    end={}
    final=inventory(root,list(rules),end)
    if final!=meta or end['excluded']!=report['excluded']:
        changed=next((n for n in set(final)|set(meta) if final.get(n)!=meta.get(n)),'scope')
        raise ValueError('Project changed during capture. Retry: '+changed)
    report.update(meta=meta,seconds=time.perf_counter()-start)
    return files


def object_data(store,record):
    sha=record[0]
    if not re.fullmatch("[0-9a-f]{64}",sha):
        raise ValueError("Invalid snapshot entry.")
    obj=store/'objects'/sha[:2]/sha
    if not isinstance(record,list) or len(record)<2 or not re.fullmatch('[a-f0-9]{64}',str(record[0])) or not obj.is_relative_to(store) or link(obj) or link(obj.parent) or link(obj.parent.parent):
        raise ValueError('Unsafe snapshot object.')
    if obj.stat().st_size!=record[1] or record[1]>MAX_FILE:
        raise ValueError('Snapshot object size mismatch: '+sha)
    if obj.stat().st_size>MAX_FILE:
        raise ValueError('Oversized snapshot object: '+sha)
    data=obj.read_bytes()
    if digest(data)!=sha:
        raise ValueError("Snapshot data failed verification.")
    return data


def store_for(p,root):
    scope=str(hub.store())+"\n"+p["name"]+"\n"+os.path.normcase(str(root))
    return base()/"projects"/digest(scope.encode())


def index(store):
    return read(store/"timeline.json",{"working":"","items":[]})


def document(store, sid):
    if not re.fullmatch("[0-9a-f]{32}",sid):
        raise ValueError("Select a snapshot.")
    path=store/"manifests"/(sid+".json")
    data=read(path,None)
    if data is None:
        raise ValueError("Snapshot unavailable. Refresh the timeline.")
    if data.get('format')==2:
        check=data.pop('checksum',None)
        if check!=fingerprint(data):
            raise ValueError('Snapshot manifest failed verification.')
        return data
    return dict(files=data,legacy=True)


def manifest(store,sid):
    return document(store,sid)['files']


def covers(doc,name):
    if doc.get('legacy'):
        return name in doc['files']
    return not exclusion(name,doc['rules']) and not any(
        '/'.join(name.split('/')[:i]) in doc['excluded'] for i in range(1,len(name.split('/'))+1))


def case_alias(root, old, new):
    """Test directory lookup, not host OS or folded names alone. No probes written."""
    if old == new or old.casefold() != new.casefold():
        return False
    src, dst = target(root, old), target(root, new)
    if not src.is_file() or not dst.is_file() or not src.samefile(dst):
        return False
    parent=root
    for x,y in zip(old.split('/'),new.split('/')):
        if x!=y:
            entries=set(os.listdir(parent))
            if x not in entries or y in entries or not (parent/x).samefile(parent/y):
                return False
        parent=parent/x
    return True


def directory_moves(root, paths, allowed, current, desired):
    # Discover actual parent names even for an addition to an empty folder.
    # A folded name alone is not proof of an alias on a case-sensitive volume.
    selected={allowed[n]:n for n in paths}
    moves={}
    for new in paths:
        if new not in desired:
            continue
        parent=root
        parts=[]
        for part in new.split('/')[:-1]:
            child=parent/part
            if not child.is_dir():
                break
            if link(child):
                raise ValueError('Linked folder: '+new)
            names=os.listdir(parent)
            actual=part if part in names else next((n for n in names if n.casefold()==part.casefold()
                    and not link(parent/n) and child.samefile(parent/n)),None)
            if actual is None:
                raise ValueError('Folder changed during restore: '+new)
            if actual!=part:
                old='/'.join(parts+[actual])
                dest='/'.join(parts+[part])
                if moves.setdefault(old,dest)!=dest:
                    raise ValueError('Conflicting folder spellings: '+new)
            parts.append(actual)
            parent=parent/actual
    for old,new in moves.items():
        i=old.count('/')
        for child in list(current['files'])+list(current['excluded']):
            if not child.startswith(old+'/'):
                continue
            dest=selected.get(child)
            # A selected deletion is gone by the time we move this folder.
            if not dest or child in current['excluded'] or (dest in desired and dest.split('/')[i]!=new.split('/')[-1]):
                raise ValueError('Cannot rename a folder with excluded or unselected contents: '+old)
    return sorted(moves.items(),key=lambda pair:pair[0].count('/'),reverse=True)


def deletion_folders(root,moves,paths,desired):
    # Only ancestors below a moving folder can obstruct its exact-entry check.
    # Record their original identities while the selected files still exist.
    moving={old for old,_ in moves}
    retained=set()
    candidates={}
    for name in paths:
        parent=name.rpartition('/')[0]
        while parent:
            if name in desired:
                folder=target(root,parent)
                if folder.is_dir():
                    info=folder.stat()
                    retained.add((info.st_dev,info.st_ino))
            elif parent not in moving and any(parent.startswith(old+'/') for old in moving):
                if parent not in candidates:
                    info=target(root,parent).stat()
                    if not info.st_ino:
                        raise ValueError('Cannot verify folder identity: '+parent)
                    candidates[parent]=info
            parent=parent.rpartition('/')[0]
    return sorted(((name,info) for name,info in candidates.items()
                   if (info.st_dev,info.st_ino) not in retained),
                  key=lambda item:item[0].count('/'),reverse=True)


def check_move(root,old,new,paths,desired):
    # Only walk selected branches. Reject any unexpected entry (including
    # excluded files, links and empty folders) before touching its contents.
    # Ancestors may still have their old spelling. Resolve the desired
    # prefix at this depth by identity, never by Unicode folding alone.
    moving=target(root,old)
    depth=old.count('/')+1
    expected={}
    for name in paths:
        parts=name.split('/')
        if name not in desired or len(parts)<=depth or parts[depth-1]!=new.rsplit('/',1)[-1]:
            continue
        if not moving.samefile(target(root,'/'.join(parts[:depth]))):
            continue
        branch=expected
        for part in parts[depth:-1]:
            branch=branch.setdefault(part,{})
        branch[parts[-1]]=desired[name][0]
    def check(folder,branch):
        if link(folder) or set(os.listdir(folder))!=set(branch):
            raise ValueError('Folder changed during restore: '+old)
        for part,value in branch.items():
            child=folder/part
            if isinstance(value,dict):
                check(child,value)
            elif link(child) or not child.is_file() or digest(child.read_bytes())!=value:
                raise ValueError('File changed during restore: '+part)
    check(target(root,old),expected)


def rename_entry(root,old,new):
    src,dst=target(root,old),target(root,new)
    names=set(os.listdir(src.parent))
    if src.name not in names or dst.name in names or not src.samefile(dst):
        raise ValueError('File changed during restore: '+old)
    os.rename(src,dst)


def common(a,b,rules,root=None):
    def keep(n):
        return (not any(map(skip,n.split('/'))) and not exclusion(n,rules)
                and covers(a,n) and covers(b,n))
    rows = [row for row in changes(a['files'],b['files']) if keep(row['path'])]
    if root is None:
        return rows
    removed = {}
    # A legacy destination records only the desired spelling. Pair aliases
    # of its recorded names, never infer an independent deletion.
    for old in a['files'].keys() - b['files'].keys():
        if keep(old) or (b.get('legacy') and covers(a,old) and not exclusion(old,rules)):
            removed.setdefault(old.casefold(), []).append(old)
    paired = set()
    for row in rows:
        if row['state']!='Added':
            continue
        new = row['path']
        for old in removed.get(new.casefold(), ()):
            if case_alias(root,old,new):
                if old in paired:
                    raise ValueError('Conflicting snapshot spellings: '+new)
                paired.add(old)
                row.update(state='Modified',previous=old)
                break
    return [row for row in rows if row['path'] not in paired]


def capture(w,p,title,kind,cid):
    title=title.strip()
    if not title or len(title)>120:
        raise ValueError("Enter a snapshot name of 1–120 characters.")
    with LOCK:
        root=hub.directory(p)
        store=store_for(p,root)
        timeline=index(store)
        rules=policy(store,p)
        prior=None
        if timeline['items']:
            try:
                prior=document(store,timeline['items'][0]['id'])
            except (OSError,ValueError):
                pass
        report={}
        started=time.time_ns()
        try:
            files=scan(root,store,rules,report,prior)
        except Exception as exc:
            timeline['warnings']=([dict(created=time.time(),error=str(exc),kind=kind)]+timeline.get('warnings',[]))[:20]
            write(store/'timeline.json',timeline)
            raise
        sid=uuid.uuid4().hex
        chat=(w.chats.get("chats") or {}).get(cid,{})
        row=dict(id=sid,title=title,kind=kind,created=time.time(),count=len(files),
                 size=sum(f[1] for f in files.values()),cid=cid or "",
                 chat=chat.get("title",""),messages=len(chat.get("messages",[])))
        doc=dict(format=2,rules=rules,files=files,meta=report.pop('meta'),started=started,excluded=report['excluded'])
        doc['checksum']=fingerprint(doc)
        row.update(metrics={k:v for k,v in report.items() if k!='excluded'},excluded=len(doc['excluded']))
        write(store/'manifests'/(sid+'.json'),doc)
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
        if w._turns.any():
            raise ValueError("Finish the current AI turn before restoring.")
        dest=document(store,sid)
        desired=dest['files']
        rules=policy(store,p)
        current=dict(rules=rules)
        before=scan(root,rules=rules,report=current)
        current['files']=before
        if fingerprint(before)!=expected:
            raise ValueError("The project changed. Compare again before restoring.")
        allowed={row["path"]:row.get("previous",row["path"]) for row in common(current,dest,rules,root)}
        if len(set(paths))!=len(paths) or not set(paths)<=allowed.keys():
            raise ValueError("The file selection changed. Compare again.")
        moves=directory_moves(root,paths,allowed,current,desired)
        prune=deletion_folders(root,moves,paths,desired) if moves else []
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
        moved=[]
        parked=[]
        def verify_empty(folder,info):
            if (link(folder) or not os.path.samestat(info,folder.stat()) or
                    folder.name not in os.listdir(folder.parent) or os.listdir(folder)):
                raise ValueError('Folder changed during restore: '+str(folder))
        def content(name):
            path=target(root,name)
            return digest(path.read_bytes()) if path.is_file() else None
        try:
            for name in paths:
                old=allowed[name]
                path=target(root,old)
                if (digest(path.read_bytes()) if path.is_file() else None)!=(
                        before[old][0] if old in before else None) or (
                        old in before and path.name not in os.listdir(path.parent)):
                    raise ValueError("File changed during restore: "+old)
                # Use the current parent spelling until all file writes succeed.
                leaf=old.rpartition('/')[0]
                actual=(leaf+'/' if leaf else '')+name.rsplit('/',1)[-1]
                if old != actual:
                    rename_entry(root,old,actual)
                done.append((name,actual,False))
                apply(name,desired)
                done[-1]=(name,actual,True)
            # Keep original directory objects (including NTFS case flags)
            # until the last move succeeds. No recursive cleanup, even on error.
            for name,info in prune:
                folder=target(root,name)
                verify_empty(folder,info)
                holding=root/('.restore-'+uuid.uuid4().hex)
                if os.path.lexists(holding):
                    raise ValueError('Restore staging name is occupied.')
                folder.rename(holding)
                parked.append((name,holding,info))
                verify_empty(holding,info)
            for old,new in moves:
                check_move(root,old,new,paths,desired)
                rename_entry(root,old,new)
                moved.append((old,new))
        except Exception as exc:
            failed=[]
            for old,new in reversed(moved):
                try:
                    rename_entry(root,new,old)
                except Exception:
                    failed.append(new)
            blocked=[]
            for name,holding,info in reversed(parked):
                try:
                    folder=target(root,name)
                    if (link(holding) or not os.path.samestat(info,holding.stat()) or
                            os.path.lexists(folder) or any(name.startswith(x+'/') for x in blocked)):
                        raise ValueError('Directory changed: '+name)
                    holding.rename(folder)
                except Exception:
                    blocked.append(name)
                    failed.append(name+' (preserved at '+holding.name+')')
            for name,actual,complete in reversed(done):
                try:
                    old=allowed[name]
                    if any(old.startswith(x+'/') for x in blocked):
                        raise ValueError('Original directory not restored: '+old)
                    now=content(actual)
                    unchanged=now==(saved[old][0] if old in saved else None)
                    if not (not complete and unchanged) and now!=(desired[name][0] if name in desired else None):
                        raise ValueError('Concurrent edit: '+name)
                    if old != actual:
                        rename_entry(root,actual,old)
                    if complete or not unchanged:
                        apply(old,saved)
                except Exception:
                    failed.append(name)
            if failed:
                raise ValueError("Rollback incomplete. Use the safety snapshot for "+", ".join(failed)) from exc
            raise
        # Commit is complete. Never undo it using partially discarded parents.
        for name,holding,info in parked:
            try:
                verify_empty(holding,info)
                holding.rmdir()
            except (OSError,ValueError) as exc:
                raise ValueError('Files restored; cleanup stopped. Inspect '+holding.name+
                                 ' (from '+name+'). Safety snapshot: '+safety['id']) from exc
        return {"restored":len(done),"safety":safety["id"]}


def snapshots(w,action,d):
    p=hub.required(d)
    root=hub.directory(p)
    store=store_for(p,root)
    cid=w.current_chat_id if app.chat_project(w.current_chat())==p["name"] else ""
    with LOCK:
        if action=="snapshot_list":
            timeline=index(store)
            if timeline['items']:
                latest=timeline['items'][0]
                try:
                    doc=document(store,latest['id'])
                    timeline['report']=dict(count=latest['count'],size=latest['size'],excluded=doc.get('excluded',{}))
                except (ValueError,OSError) as exc:
                    timeline['report']=dict(errors=[str(exc)])
            return dict(timeline,rules=policy(store,p))
        if action=='snapshot_preview':
            report={}
            inventory(root,d['rules'],report,True)
            return report
        if action=='snapshot_policy':
            if d.get('reset'):
                (store/'scope.json').unlink(missing_ok=True)
            else:
                write(store/'scope.json',validate(d['rules']))
            return {'ok':True}
        if action=='snapshot_scope':
            doc=document(store,d['id'])
            return dict(rules=doc.get('rules'),excluded=doc.get('excluded',{}))
        if action=="snapshot_save":
            if w._turns.any():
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
        dest=document(store,d['right'])
        b=dest['files']
        rules=policy(store,p)
        src=document(store,left) if left else dict(rules=rules,excluded={})
        if action=="snapshot_compare":
            if not left:
                src['files']=scan(root,rules=rules,report=src)
            rows=common(src,dest,rules,None if left else root)
            for doc in (dest,src) if left else (dest,):
                for row in rows:
                    if row['path'] in doc['files']:
                        object_data(store,doc['files'][row['path']])
            return dict(rows=rows,expected=fingerprint(src['files']))
        name=d["path"]
        target(root,name)
        if exclusion(name,rules) or not covers(src,name) or not covers(dest,name):
            raise ValueError('Outside shared snapshot scope.')
        a=src.get('files',{})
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
    clone={k:copy.deepcopy(chat[k]) for k in ("project","temperature","thinking","model","studio","plan","reviews_off") if k in chat}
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
        self.cards=saved.get("cards",[])+[dict(r,key=k) for k,r in saved.get("active",{}).items()]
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

    def finish(self,key,earlier=False):
        """It is done. `earlier`: so is what an earlier run left under this key."""
        with self.lock:
            cards=[r for r in self.cards if not earlier or r.get("key")!=key]
            if key not in self.active and len(cards)==len(self.cards):
                return
            self.active.pop(key,None)
            self.cards=cards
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
            self.seen={key for key in self.seen if key[0]!=cid}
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
