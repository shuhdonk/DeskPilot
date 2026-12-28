"""DeskPilot project profiles. Chat membership and MEMORY.md remain authoritative."""
import hashlib
import json
import os
import threading
import time
from pathlib import Path

import deskpilot as app
import connection
import game_studio

LOCK = threading.RLock()
SKIP = {"node_modules", "__pycache__", "venv", "dist", "build", "target", "vendor", "bin", "obj"}
LANGS = {"py":"Python", "js":"JavaScript", "jsx":"JavaScript", "ts":"TypeScript", "tsx":"TypeScript",
         "gd":"GDScript", "cs":"C#", "go":"Go", "rs":"Rust", "cpp":"C++", "lua":"Lua",
         "html":"HTML", "java":"Java", "swift":"Swift", "kt":"Kotlin", "c":"C", "rb":"Ruby"}
COMMANDS = ("run", "build", "test", "package")
FIELDS = ("language", "framework", "model", "development", "instructions", "status", *COMMANDS)
TEMPLATES = {
    "Python app": ("Python", "", {"main.py": 'def main():\n    print("Hello, DeskPilot!")\n\nif __name__ == "__main__":\n    main()\n',
                                 "test_main.py": 'import unittest\nimport main\n\nclass AppTest(unittest.TestCase):\n    def test_entry(self):\n        self.assertTrue(callable(main.main))\n'},
                   {"run":"python main.py", "test":"python -m unittest"}),
    "Browser game": ("JavaScript", "Canvas", {
        "index.html": '<!doctype html><meta charset="utf-8"><title>Catch the light</title><style>body{background:#101526;color:white;text-align:center;font:18px system-ui}canvas{background:#1e2945;max-width:95%;touch-action:none}</style><p>Click the light to score</p><canvas width="720" height="400"></canvas><script src="game.js"></script>',
        "game.js": """const canvas = document.querySelector('canvas');
const ctx = canvas.getContext('2d');
let score = 0, x = 360, y = 200;
function draw() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = '#60efd2';
  ctx.font = '20px system-ui';
  ctx.fillText('Score ' + score, 20, 30);
  ctx.beginPath();
  ctx.arc(x, y, 24, 0, 2 * Math.PI);
  ctx.fill();
}
canvas.onpointerdown = event => {
  const r = canvas.getBoundingClientRect();
  const dx = (event.clientX - r.left) * canvas.width / r.width - x;
  const dy = (event.clientY - r.top) * canvas.height / r.height - y;
  if (Math.hypot(dx, dy) > 24) return;
  score++;
  x = 30 + Math.random() * 660;
  y = 65 + Math.random() * 305;
  draw();
};
draw();
"""}, {"run":"python -m http.server 8000 --bind 127.0.0.1"}),
    "Web dashboard": ("HTML", "Vanilla JS", {
        "index.html": '<!doctype html><meta charset="utf-8"><title>Dashboard</title><link rel="stylesheet" href="style.css"><main><h1>Dashboard</h1><article>Local time <strong></strong></article></main><script src="app.js"></script>',
        "style.css": 'body{background:#101826;color:#f1f5ff;font:18px system-ui}main{max-width:960px;margin:8vh auto}article{background:#243145;padding:2rem;border-radius:14px}strong{float:right;color:#74e3c5}',
        "app.js": "function tick(){ document.querySelector('strong').textContent = new Date().toLocaleTimeString(); }\ntick();\nsetInterval(tick,1000);\n"},
        {"run":"python -m http.server 8000 --bind 127.0.0.1"}),
    **game_studio.templates(),
    "Blank": ("", "", {}, {}),
}


def store():
    scope = hashlib.sha256(os.fsencode(str(app.projects_root().resolve()))).hexdigest()[:20]
    return Path(app.DATA_DIR or app.CHATS_FILE.parent) / "project_profiles" / scope


def profile_path(name):
    key = app.project_key(name)
    if not key:
        raise ValueError("Choose a valid project name.")
    return store() / (hashlib.sha256(key.encode()).hexdigest() + ".json")


def read(name):
    path = profile_path(name)
    return json.loads(path.read_text("utf-8")) if path.is_file() else {}


def project_brief(name):
    if not app.project_key(name):
        return ""
    try:
        p = read(name)
        if not p:
            return ""
        lines = [f"{k.capitalize()}: {p[k]}" for k in ("folder", "language", "framework", "development", "instructions") if p.get(k)]
        if p.get("run") == TEMPLATES["Python app"][3]["run"]:
            lines.append("Projects > Run uses python main.py. When building an app, check for the "
                         "template's Hello, DeskPilot! and callable-only test_main.py. If still present, "
                         "wire the entry point to the actual app and test real behavior. Preserve user code.")
        return "Active project settings (use absolute paths within the allowed workspace)\n" + "\n".join(lines)
    except (ValueError, OSError, TypeError, KeyError):
        return ""


def checked(path):
    if not path or not Path(path).expanduser().is_absolute():
        raise ValueError("Choose an absolute folder path.")
    root = Path(path).expanduser().resolve()
    ws = getattr(app, "_ACTIVE_FILE_WORKSPACE", "")
    if ws and not root.is_relative_to(Path(ws).expanduser().resolve()):
        raise ValueError("Choose a folder inside the configured File Workspace.")
    return root


def child(root, rel):
    path = (root / rel).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Choose a file inside this project.")
    return path


def visible(p):
    return not (p.name.startswith(".") or p.name in SKIP or p.is_symlink() or
                getattr(p, "is_junction", lambda: False)())


def walk(root):
    start = time.monotonic()
    n = 0
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if visible(base / d))
        for name in sorted(files):
            p = base / name
            if not visible(p) or not p.is_file():
                continue
            if n >= 12000 or time.monotonic() - start > 5:
                yield None
                return
            n += 1
            yield p


def analyze(root):
    counts, recent, total, partial = {}, [], 0, False
    for p in walk(root):
        if p is None:
            partial = True
            break
        total += 1
        lang = LANGS.get(p.suffix[1:].lower())
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
        try:
            recent.append((p.stat().st_mtime, p.relative_to(root).as_posix()))
        except OSError:
            pass
    framework = next((label for f,label in [("project.godot","Godot"),("manage.py","Django"),
                     ("ProjectSettings/ProjectVersion.txt","Unity"),("Cargo.toml","Cargo"),
                     ("go.mod","Go modules"),("package.json","Node.js")] if (root/f).is_file()), "")
    pkg = root / "package.json"
    if framework == "Node.js" and visible(pkg) and pkg.stat().st_size < 500000:
        try:
            data = json.loads(pkg.read_text("utf-8"))
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            framework = next((x for x in ["next","react","vue","svelte","electron","express"] if x in deps), framework)
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return dict(count=total, partial=partial, language=max(counts,key=counts.get,default=""),
                framework=framework, recent=sorted(recent, reverse=True)[:8])


def files(root, rel="", query=""):
    base = child(root, rel)
    if not query:
        if base.is_file():
            with base.open("rb") as f:
                data = f.read(100001)
            if b"\x00" in data:
                return {"text":"Binary file · preview unavailable"}
            return {"text":data[:100000].decode("utf-8", "replace"), "partial":len(data)>100000}
        rows = sorted([(p.is_dir(), p.relative_to(root).as_posix()) for p in base.iterdir()
                       if visible(p) and (p.is_file() or p.is_dir())], key=lambda x:(not x[0],x[1].lower()))
        return {"rows":rows}
    hits, remaining, partial = [], 32000000, False
    q = query.casefold()
    for p in walk(root):
        if p is None or len(hits)>=150:
            partial = True
            break
        name = p.relative_to(root).as_posix()
        if q in name.casefold():
            hits.append([False,name,"Filename"])
            continue
        try:
            size = p.stat().st_size
            if size > 1000000 or size > remaining:
                partial = True
                continue
            remaining -= size
            data = p.read_bytes()
            if b"\0" in data:
                continue
            for i, line in enumerate(data.decode("utf-8","replace").splitlines(),1):
                at = line.casefold().find(q)
                if at >= 0:
                    hits.append([False,name,f"Line {i} · "+line[max(0,at-45):at+100].strip(),i])
                    if len(hits)>=150:
                        partial = True
                        break
        except OSError:
            partial = True
    return {"rows":hits,"partial":partial}


def memory(name):
    path = checked(app.project_memory_path(name))
    if not path.is_relative_to(app.projects_root().resolve()):
        raise ValueError("Invalid project memory location.")
    data = path.read_bytes() if path.is_file() else b""
    return dict(path=str(path), text=data.decode("utf-8-sig"), revision=hashlib.sha256(data).hexdigest())


def follow_renames(renamed):
    """The projects whose new chats start with a connection that has another name now."""
    for path in store().parent.glob("*/*.json"):
        try:
            with LOCK:
                p = json.loads(path.read_text("utf-8"))
                name = connection.new_name(p.get("model"), renamed)
                if name != p.get("model"):
                    app._atomic_write(path, json.dumps(dict(p, model=name, updated=str(time.time_ns())), ensure_ascii=False, indent=2))
        except Exception as e:
            print("[projects] %s: %s" % (path.name, e))


def required(data):
    p = read(data["name"])
    if not p or p["updated"] != data.get("updated"):
        raise ValueError("Project changed. Reopen Projects to refresh.")
    return p


def directory(p):
    root = checked(p["folder"])
    if not root.is_dir():
        raise ValueError("Folder unavailable. Reconnect it in Profile.")
    return root


def destination(parent, key):
    # Use the same computation for the preview and the exclusive mkdir.
    target = parent / key
    if target.is_symlink() or getattr(target, "is_junction", lambda: False)():
        raise ValueError("Choose a different name. The destination is a linked path.")
    return child(parent, key)


def preview(data):
    """Suggest paths without creating anything or walking entire project trees."""
    key = app.project_key(data.get("name"))
    if not key:
        return {"warning": "Enter a project name with letters or numbers."}
    parent = directory(data) if data.get("folder") else None
    target = destination(parent, key) if parent else None
    nested = bool(parent and app.project_key(parent.name) == key)
    matches = {}
    limited = False

    def add(path, profile=""):
        if not path or (path in matches and not profile):
            return
        matches[path] = {"folder": str(path), "profile": profile}

    if nested:
        add(parent)
    if target and target.is_dir():
        add(target)
    profile = read(key)
    if profile:
        try:
            add(checked(profile["folder"]), profile["name"])
        except (ValueError, OSError):
            limited = True
    # Direct descendants only. Include normalized spellings on case-sensitive
    # filesystems, even when there are several matches for the same key.
    roots = [parent, app.projects_root()]
    if getattr(app, "_ACTIVE_FILE_WORKSPACE", ""):
        roots.append(app.default_workspace_root())
    for base in dict.fromkeys(roots):
        if not base or not base.is_dir():
            continue
        try:
            base = checked(base)
            exact = base / key
            if visible(exact) and exact.is_dir():
                add(checked(exact))
            with os.scandir(base) as entries:
                for i, entry in enumerate(entries):
                    if i >= 2000 or len(matches) >= 12:
                        limited = True
                        break
                    if app.project_key(entry.name) != key:
                        continue
                    path = Path(entry.path)
                    if visible(path) and entry.is_dir(follow_symlinks=False):
                        add(checked(path))
        except (OSError, ValueError):
            limited = True
    # Only search more deeply on request. Skip linked paths and generated
    # trees, bound both work and returned results, and disclose truncation.
    if data.get('search') and getattr(app, '_ACTIVE_FILE_WORKSPACE', ''):
        start = time.monotonic()
        queue = [checked(app.default_workspace_root())]
        scanned = 0
        for base in queue:
            if len(matches) >= 12 or scanned >= 20000 or time.monotonic() - start >= 1.5:
                limited = True
                break
            try:
                with os.scandir(base) as entries:
                    for entry in entries:
                        scanned += 1
                        if scanned >= 20000 or len(matches) >= 12 or time.monotonic() - start >= 1.5:
                            limited = True
                            break
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        path = Path(entry.path)
                        if not visible(path) or entry.name in {'_scratch', '_archive', '_agents', 'Agents'}:
                            continue
                        if app.project_key(entry.name) == key:
                            add(checked(path))
                        queue.append(path)
            except (OSError, ValueError):
                limited = True
    return dict(destination=str(target) if target else "", nested=nested,
                searchable=bool(getattr(app, '_ACTIVE_FILE_WORKSPACE', '')),
                exists=bool(target and target.exists()), registered=bool(profile),
                matches=list(matches.values()), limited=limited)


def save(data):
    p = required(data) if data.get("updated") else {}
    name, folder, _ = app.resolve_project(data["name"])
    if not name:
        raise ValueError("Enter a valid name using letters or numbers.")
    if not p and read(name):
        raise ValueError("This project already has a profile. Select it from Projects.")
    if not checked(folder).is_relative_to(app.projects_root().resolve()):
        raise ValueError("Invalid memory folder.")
    root = checked(data["folder"])
    template = data.get("template") if not p else ""
    tasks = data.get("tasks", [])
    if not isinstance(tasks,list) or len(tasks)>500 or any(not isinstance(t,dict) or
           not isinstance(t.get("title"),str) or not t["title"].strip() or len(t["title"])>300 or
           t.get("state") not in ("To do","Doing","Done") for t in tasks):
        raise ValueError("Use up to 500 tasks with titles of 1–300 characters.")
    values = {k:str(data.get(k,"")).strip() for k in FIELDS}
    if any(len(v) > (8000 if k=="instructions" else 2000) for k,v in values.items()):
        raise ValueError("Instructions can use 8,000 characters and other fields 2,000.")
    if template:
        lang, framework, sources, commands = TEMPLATES[template]
        key = app.project_key(name)
        nested = app.project_key(root.name) == key
        root = destination(root, key)
        if data.get("destination", str(root)) != str(root):
            raise ValueError("The destination changed. Check the folder and try again.")
        if nested and data.get("confirm_nested") != str(root):
            raise ValueError("Confirm the nested project folder or import the parent instead.")
        root.mkdir(exist_ok=False)
        for filename, content in {"README.md":"# "+name+"\n", **sources}.items():
            with (root/filename).open("x",encoding="utf-8") as f:
                f.write(content)
        values.update(language=lang,framework=framework,**commands)
    elif not root.is_dir():
        raise ValueError("Choose an existing folder.")
    folder.mkdir(exist_ok=True, parents=True)
    p = dict(values, name=name, folder=str(root), tasks=tasks, updated=str(time.time_ns()))
    path = profile_path(name)
    path.parent.mkdir(parents=True,exist_ok=True)
    app._atomic_write(path,json.dumps(p,ensure_ascii=False,indent=2))
    return p


def dispatch(api, action, data):
    w = api.w
    if action == "list":
        rows = [json.loads(path.read_text("utf-8")) for path in store().glob("*.json")]
        return {"projects":sorted(rows,key=lambda p:p["updated"],reverse=True),
                "templates":list(TEMPLATES), "workspace":str(app.projects_root())}
    if action == "preview":
        return preview(data)
    if action == "pick":
        path = app.filedialog.askdirectory(title="Select a project folder")
        return {"folder":str(checked(path))} if path else {"cancelled":True}
    if action == "analyze":
        return analyze(directory(data))
    if action == "save":
        with LOCK:
            return {"profile":save(data)}
    p = required(data)
    if action == "files":
        return files(directory(p),data.get("rel",""),data.get("query","").strip())
    if action == "memory":
        import memory_hub
        with LOCK, memory_hub.LOCK:
            result = memory(p["name"])
            if "text" in data:
                if result["revision"] != data.get("revision"):
                    raise ValueError("Memory changed on disk. Copy your edits and reload before saving.")
                if len(data["text"])>500000:
                    raise ValueError("Memory exceeds 500,000 characters.")
                memory_hub.Store(getattr(w,"settings",{})).dispatch("save",dict(
                    key=p["name"]+"/MEMORY.md",text=data["text"],revision=result["revision"]))
                result = memory(p["name"])
            return result
    cid = data.get("cid")
    def apply():
        if not cid or cid != w.current_chat_id or w._busy:
            raise ValueError("Select an idle chat and retry.")
        if action == "link":
            directory(p)
            if data.get("fresh") is True:
                chat = w.current_chat()
                if chat and not chat.get("messages") and chat.get("title") == "New Chat":
                    titles = {str(c.get("title") or "").strip().casefold()
                              for k, c in w.chats["chats"].items() if k != cid}
                    title = p["name"]
                    number = 2
                    while title.casefold() in titles:
                        title = f'{p["name"]} ({number})'
                        number += 1
                    chat["title"] = title
                    chat["_project_named"] = True
                    # Linking normally saves both changes in one write.
                    if chat.get("project") == p["name"]:
                        app.save_chats(w.chats)
            w._set_active_project(p["name"],chat_id=cid)
            w._update_project_topbar()
            w._refresh_chat_list()
            w._chrome_dirty = True
            return {"linked":True}
        if app.chat_project(w.current_chat()) != p["name"]:
            raise ValueError("Link this chat to the project before starting a command.")
        return approved_command(w, p, data, cid)
    if action in ("link","execute"):
        if action == "execute":
            if data.get("kind") not in COMMANDS or not p[data["kind"]]:
                raise ValueError("Save a command first.")
            if not w._win.create_confirmation_dialog("Run project command?", p["folder"]+"\n\n"+p[data["kind"]]):
                return {"cancelled":True}
            required(data)
        return api._call(apply)
    raise ValueError("Unknown project action.")


def approved_command(w, p, data, cid, workflow=False):
    if w._tools_off_snapshot() is not None or any(w._tool_chip_state(k)=="off" or w._perm_get(k)=="off"
                                                   for k in ("run_background","run_shell")):
        raise ValueError("Shell or background commands are disabled in this chat.")
    root = directory(p)
    command = p[data["kind"]] if data["kind"] in COMMANDS else ""
    if not command or command != data.get("command") or root != Path(data["folder"]):
        raise ValueError("Save and review the command before running it.")
    argv, script, truncated, refusal = w._shell_argv(command)
    if refusal or not argv or truncated:
        if script:
            Path(script).unlink(missing_ok=True)
        raise ValueError(refusal or "Command too long.")
    result = w._bg_spawn(command, argv, script, str(root), owner=cid)
    if not workflow and hasattr(w, "_lab") and result.get("id") and data["kind"] in ("build","test"):
        turn = w._lab.last.get(cid)
        if turn:
            w._lab.jobs[result["id"]] = turn["id"], turn["task"], data["kind"]
    w._chrome_dirty = True
    return result
