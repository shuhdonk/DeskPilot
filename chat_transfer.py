"""Take chats to another computer: save single or all chats to one file, and add chats from such a file.

A chats file (.dpchats) is a ZIP: chats.json lists the chats, chats/00001.json is a chat without its archived
messages, chats/00001/0.json one archived part, images/ holds the pictures. Chats are always added next to the
existing ones. The file may come from anyone: only known fields are taken over, pictures get new names, and no
path in it is ever opened. A deskpilot_chats.json from a copied profile folder can be read too."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import uuid
import zipfile

import deskpilot as app
from conversation_store import ARCHIVE, encode

FORMAT, VERSION, SUFFIX = "deskpilot-chats", 1, ".dpchats"
# What makes up a conversation. Left behind: checkpoints (Revert needs the files of the old computer), studio_tools
# (a permission, to be given again), task_progress (a task under way) and an agent's folders. Every field has to be
# of the kind the app expects: one odd value could keep a chat from opening.
def kinds(texts="", numbers="", flags="", lists=""):
    return dict({k: str for k in texts.split()}, **{k: (int, float) for k in numbers.split()}, **{k: bool for k in flags.split()}, **{k: list for k in lists.split()})


CHAT = kinds("title created temperature thinking project handoff_summary plan_doc studio _auto_title", "handoff_used handoff_total",
             "plan _project_named", "todos agents workflow_history")
MESSAGE = kinds("role tool_call_id name ts finish_reason tnote dp_model served_by dp_checks team", "steered dur toks teamauto reasoning_tokens",
                lists="unans")
AGENT = kinds("id job name task state outcome endpoint note report routing ep_req project restart_of mode model title role fell review",
              "tokens tasks steps calls chars dur ts temp tok_in tok_out cost cost_n cost_gap", lists="changed")
# The review of an agent's work: {"reviews": [...]}, and what versions before 1.3.0 show instead.
REVIEW = kinds("state kind note error", "task_no round findings t", lists="reviews reviewers failed bill runs")
REVIEWER = kinds("name model where error", "tok_in tok_out cost dur")
BRANCH = kinds("id title", "index")
TODO = kinds("text", flags="done")
RUN = kinds("name goal project state id note recovered_from", "parallel minutes limit tokens started ended", "from_ai", "steps")
STEP = kinds("role model instructions state label uid agent activity spend report outcome partial", "number started steps calls tokens ended changes code",
             "shortened", "after")
ROLES = ("system", "user", "assistant", "tool")
CHAT_ID = r"[0-9A-Za-z_-]{1,64}"
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
JSON_MAX, PICTURE_MAX = 512*1024*1024, 64*1024*1024


def fits(value, kind):
    if isinstance(value, bool) and kind is not bool:
        return False
    return isinstance(value, kind) and (not isinstance(value, (int, float)) or abs(value) < 1e15)       # nor NaN


def take_over(row, kind, plain={}):
    """The known fields of a row that are what they should be. A project is the name of a folder among the projects, never a place."""
    out = {k: v for k, v in row.items() if k in kind and fits(v, kind[k])}
    if "project" in out and (":" in out["project"] or not app.project_key(out["project"])):
        del out["project"]
    for k, item in plain.items():
        if k in out:
            out[k] = [v for v in out[k] if fits(v, item)]
    return out



def rows_of(value, kind, plain={}):
    return [take_over(r, kind, plain) for r in value if isinstance(r, dict)]


def part(p):
    """A piece of a message: text, a stored picture, or one that is inside the message."""
    if isinstance(p, dict):
        if p.get("type") == "text" and isinstance(p.get("text"), str):
            return {"type": "text", "text": p["text"]}
        if p.get("type") == "image_ref" and isinstance(p.get("path", ""), str):
            return {"type": "image_ref", "path": p.get("path", "")}
        if p.get("type") == "image_url" and isinstance(p.get("image_url"), dict) and str(p["image_url"].get("url")).startswith("data:image/"):
            return p
    return None


def is_call(c):
    f = c.get("function") if isinstance(c, dict) else None
    return isinstance(f, dict) and isinstance(f.get("name"), str) and isinstance(f.get("arguments"), str) and isinstance(c.get("id", ""), str)


def messages(rows):
    out = []
    for m in rows if isinstance(rows, list) else ():
        if not isinstance(m, dict) or m.get("role") not in ROLES:
            continue
        content = m.get("content", "")              # an odd one becomes empty: a tool's answer must keep its place after the call
        new = dict(take_over(m, MESSAGE, {"unans": (str, int)}), content=content if isinstance(content, (str, list, type(None))) else "")
        if isinstance(new["content"], list):
            new["content"] = [p for p in map(part, new["content"]) if p]
        calls = m.get("tool_calls")
        if isinstance(calls, list) and calls and all(map(is_call, calls)):
            new["tool_calls"] = calls
        if isinstance(m.get("dp_speed"), dict):
            new["dp_speed"] = {k: v for k, v in m["dp_speed"].items() if v is None or isinstance(v, bool) or fits(v, (str, int, float))}
        out.append(new)
    return out


def review(info):
    out = take_over(info, REVIEW, {"reviewers": str, "failed": str})
    known = dict.fromkeys(app.reviewer.blank())
    if out.get("kind") not in ("changes", "report"):
        out.pop("kind", None)
    if "reviews" in out:
        out["reviews"] = [dict(app.reviewer.known({k: v for k, v in r.items() if k in known and fits(v, type(v))}), **take_over(r, kinds("evidence_summary")))
                          for r in out["reviews"] if isinstance(r, dict)]
    for k in ("bill", "runs"):
        if k in out:
            out[k] = rows_of(out[k], REVIEWER)
    return out


def clean(chat):
    """(the chat with what can move, its archived parts), as new outer objects."""
    if not isinstance(chat, dict) or not isinstance(chat.get("messages"), list):
        raise ValueError("A chat in this file is damaged.")
    out = take_over(chat, CHAT)
    out["title"] = (out.get("title") or "Chat")[:300]
    for k, kind, plain in (("agents", AGENT, {"changed": str}), ("todos", TODO, {}), ("workflow_history", RUN, {})):
        if k in out:
            out[k] = rows_of(out[k], kind, plain)
    for row, source in zip(out.get("agents", ()), [a for a in chat["agents"] if isinstance(a, dict)] if "agents" in out else ()):
        if isinstance(source.get("review_info"), dict):
            row["review_info"] = review(source["review_info"])
    if "workflow_history" in out:
        out["workflow_history"] = [dict(r, steps=[dict(dict(after=[]), **s) for s in rows_of(r.get("steps", ()), STEP, {"after": (str, int)}) if {"role", "state"} <= s.keys()])
                                   for r in out["workflow_history"] if {"id", "state"} <= r.keys()]
        for steps in (r["steps"] for r in out["workflow_history"]):
            there = {str(n) for n in range(1, len(steps)+1)}
            for s in steps:
                s["after"] = [n for n in s["after"] if str(n) in there]
    branch = take_over(chat["branch"], BRANCH) if isinstance(chat.get("branch"), dict) else {}
    if branch.keys() == BRANCH.keys() and re.fullmatch(CHAT_ID, branch["id"]):
        out["branch"] = branch
    out["messages"] = messages(chat["messages"])
    old = chat.get(ARCHIVE)
    parts = [dict(take_over(p, kinds("timestamp summary_text", "compaction_number")), messages=messages(p.get("messages")))
             for p in ([old] if isinstance(old, dict) else old if isinstance(old, list) else ()) if isinstance(p, dict)]
    return out, parts


def pictures(rows, change=None):
    """The picture parts of these messages. With `change`, the messages with each such part replaced by change(part)."""
    found, out = [], []
    for m in rows:
        if isinstance(m.get("content"), list):
            content = []
            for p in m["content"]:
                if isinstance(p, dict) and p.get("type") == "image_ref":
                    found.append(p)
                    p = change(p) if change else p
                content.append(p)
            m = dict(m, content=content)
        out.append(m)
    return out if change else found


def mark(chat, parts):
    """The same for two chats that say the same. Where a picture is kept does not count."""
    h = hashlib.sha256()
    for rows in [p["messages"] for p in parts]+[chat["messages"]]:
        for m in pictures(rows, lambda p: {"type": "image_ref"}):
            h.update(json.dumps(m, sort_keys=True, ensure_ascii=True).encode()+b"\n")
        h.update(b"\n")
    return h.hexdigest()


def about(cid, chat, parts):
    return dict(id=cid, title=chat["title"], project=chat.get("project", ""), created=chat.get("created", ""),
                messages=len(chat["messages"])+sum(len(p["messages"]) for p in parts))


# ── saving to a file ─────────────────────────────────────────────────────
def save(path, chats):
    """Write these chats ({id: chat}) and read them back. An existing file is replaced only by a complete, checked one."""
    path = Path(path)
    if not chats:
        raise ValueError("Choose at least one chat.")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name+".", suffix=".tmp", delete=False) as tmp:
        scratch = Path(tmp.name)
    try:
        listed, stored, missing = [], {}, 0
        with zipfile.ZipFile(scratch, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for n, (cid, source) in enumerate(chats.items(), 1):
                chat, parts = clean(source)
                body, texts = encode(chat), [encode(p) for p in parts]
                chat, parts = json.loads(body), [json.loads(t) for t in texts]      # what is written, even if the chat goes on
                own = {}
                for p in pictures([m for p in parts for m in p["messages"]]+chat["messages"]):
                    where = str(p.get("path") or "")
                    if where and where not in own:
                        own[where] = stored[where] if where in stored else _put_picture(z, where, stored)
                        missing += own[where] is None
                for i, text in enumerate(texts):
                    z.writestr("chats/%05d/%d.json" % (n, i), text)
                z.writestr("chats/%05d.json" % n, body)
                listed.append(dict(about(cid, chat, parts), file="chats/%05d" % n, parts=len(parts), mark=mark(chat, parts),
                                   pictures={k: v for k, v in own.items() if v}))
            z.writestr("chats.json", encode(dict(format=FORMAT, version=VERSION, app=app.VERSION, chats=listed)))
        with File(scratch) as check:
            if check.archive.testzip() or any(mark(*check.chat(r)) != r["mark"] for r in check.rows):
                raise OSError("The saved file could not be read back. Nothing was exported.")
        os.replace(scratch, path)
        return dict(path=str(path), count=len(listed), missing=missing)
    finally:
        scratch.unlink(missing_ok=True)


def beside(folder, where):
    """The picture `where` in this picture folder: a profile can have been moved since the chat was written."""
    return folder/PureWindowsPath(where).name                       # splits at / and \ alike


def _put_picture(z, where, stored):
    file = Path(where)
    if not file.is_file() and PureWindowsPath(where).parent.name == "generated_images":
        file = beside(Path(app.GEN_DIR), where)
    name = None
    try:
        if file.suffix.lower() in PICTURES and file.stat().st_size <= PICTURE_MAX:
            data = file.read_bytes()
            name = "images/"+hashlib.sha256(data).hexdigest()+file.suffix.lower()
            if name not in z.NameToInfo:
                z.writestr(name, data, compress_type=zipfile.ZIP_STORED)
    except OSError:
        name = None                 # gone from this computer as well: the chat shows a note in its place
    stored[where] = name
    return name


# ── reading a file ───────────────────────────────────────────────────────
class File:
    """A chats file, or the deskpilot_chats.json of a copied profile folder (its pictures lie next to it)."""
    def __init__(self, path):
        self.path, self.archive, self.whole = Path(path), None, None
        try:
            if zipfile.is_zipfile(self.path):
                self.archive = zipfile.ZipFile(self.path)
                top = self._json("chats.json")
                if not isinstance(top, dict) or top.get("format") != FORMAT:
                    raise KeyError
                if top.get("version") != VERSION:
                    raise ValueError("This file comes from a newer DeskPilot. Update this one first.")
                self.rows = [r for r in top["chats"] if self._sound(r)]
                if len(self.rows) != len(top["chats"]):
                    raise KeyError
            else:
                self.whole = json.loads(self.path.read_text(encoding="utf-8"))["chats"]
                self.rows = []
                for cid, source in self.whole.items():
                    chat, parts = clean(source)
                    self.rows.append(dict(about(cid, chat, parts), mark=mark(chat, parts)))
        except (KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
            self.close()
            raise ValueError("This is not a DeskPilot chats file.") from exc
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        if self.archive:
            self.archive.close()

    @staticmethod
    def _sound(r):
        return (isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("id", "title", "project", "created", "file", "mark"))
                and all(type(r.get(k)) is int and r[k] >= 0 for k in ("messages", "parts"))
                and re.fullmatch(r"chats/\d{5,}", r["file"]) and isinstance(r.get("pictures"), dict))

    def _bytes(self, name, limit):
        info = self.archive.getinfo(name)
        if info.file_size > limit:
            raise ValueError("This file holds an entry that is too large.")
        return self.archive.read(info)

    def _json(self, name):
        return json.loads(self._bytes(name, JSON_MAX))

    def chat(self, row):
        if self.whole is not None:
            return clean(self.whole[row["id"]])
        source = self._json(row["file"]+".json")
        if not isinstance(source, dict):
            raise ValueError("A chat in this file is damaged.")
        source[ARCHIVE] = [self._json("%s/%d.json" % (row["file"], i)) for i in range(row["parts"])]
        return clean(source)

    def picture(self, row, where):
        """(bytes, ending) of the picture the chat knows as `where`, or None. `where` itself is never opened."""
        if self.whole is not None:
            file = beside(self.path.parent/"generated_images", where)
            ending = file.suffix.lower()
            if ending in PICTURES and file.is_file() and not file.is_symlink() and file.stat().st_size <= PICTURE_MAX:
                return file.read_bytes(), ending
            return None
        name = row["pictures"].get(where)
        if not isinstance(name, str) or not re.fullmatch(r"images/[0-9a-f]{64}(\.\w+)", name) or Path(name).suffix not in PICTURES:
            return None
        try:
            return self._bytes(name, PICTURE_MAX), Path(name).suffix
        except KeyError:
            return None


def compare(rows, chats):
    """Mark the chats in a file that are here already, word for word."""
    counts, known = {}, set()
    wanted = {r["messages"] for r in rows}
    for cid, source in chats.items():
        try:
            chat, parts = clean(source)
        except ValueError:
            continue
        n = about(cid, chat, parts)["messages"]
        if n in wanted:
            known.add(mark(chat, parts))
    return [dict({k: r[k] for k in ("id", "title", "project", "created", "messages")}, here=r["mark"] in known) for r in rows]


def take(file, ids, folder):
    """Read the chosen chats and put their pictures into `folder`. Returns ([(id, chat)], pictures written, pictures missing)."""
    out, made, missing = [], [], 0
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for row in file.rows:
            if row["id"] not in ids:
                continue
            chat, parts = file.chat(row)
            placed = {}
            def here(p):
                where = str(p.get("path") or "")
                if where not in placed:
                    got = file.picture(row, where) if where else None
                    placed[where] = ""
                    if got:
                        target = folder/("import_"+uuid.uuid4().hex[:12]+got[1])
                        made.append(target)
                        target.write_bytes(got[0])
                        placed[where] = str(target)
                return {"type": "image_ref", "path": placed[where]}
            chat["messages"] = pictures(chat["messages"], here)
            if parts:
                chat[ARCHIVE] = [dict(p, messages=pictures(p["messages"], here)) for p in parts]
            try:
                encode(chat).encode()
            except UnicodeEncodeError as exc:
                raise ValueError("A chat in this file is damaged.") from exc
            missing += sum(not v for v in placed.values())
            out.append((row["id"], chat))
        return out, made, missing
    except BaseException:
        discard(made)
        raise


def discard(made):
    for file in made:
        file.unlink(missing_ok=True)


def add(chats, new):
    """Put the new chats on top, in their own order. An id that is taken gets a new one: nothing is replaced."""
    ids, renamed = [], {}
    for cid, chat in new:
        if cid in chats["chats"] or not re.fullmatch(CHAT_ID, cid):
            if cid in chats["chats"]:
                chat["title"] += " (imported)"
            new_id = uuid.uuid4().hex[:10]
            renamed[cid], cid = new_id, new_id
        chats["chats"][cid] = chat
        ids.append(cid)
    for cid in ids:
        branch = chats["chats"][cid].get("branch")
        if branch and branch["id"] in renamed:
            branch["id"] = renamed[branch["id"]]
    chats["order"][:0] = ids
    return ids


# ── the page's calls ─────────────────────────────────────────────────────
def handle(api, action, d):
    w = api.w
    def ask(fn):
        got = api._call(fn, timeout=600)
        if isinstance(got, dict) and isinstance(got.get("error"), str):
            raise ValueError(got["error"])
        return got
    def held(ids=None):
        """The chats as they are now. Outer objects only: the messages are read one by one later."""
        return {k: dict(c, messages=list(c.get("messages") or []), **({ARCHIVE: list(c[ARCHIVE])} if isinstance(c.get(ARCHIVE), list) else {}))
                for k in w.chats["order"] for c in [w.chats["chats"].get(k)] if isinstance(c, dict) and (ids is None or k in ids)}
    if action == "chats_list":
        rows = []
        for cid, source in ask(held).items():
            try:
                rows.append(about(cid, *clean(source)))
            except ValueError:
                pass
        return dict(rows=rows)
    if action == "chats_save":
        chats = ask(lambda: held(set(d["ids"])))
        if not chats:
            raise ValueError("Choose at least one chat.")
        name = "DeskPilot-chats-"+datetime.now().strftime("%Y-%m-%d")
        if len(chats) == 1:
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", next(iter(chats.values())).get("title") or "Chat")[:80].strip(" .") or name
        path = ask(lambda: app.filedialog.asksaveasfilename(parent=w._dlg_parent(), title="Save chats", initialfile=name+SUFFIX,
                                                            defaultextension=SUFFIX, filetypes=[("DeskPilot chats", "*"+SUFFIX)]))
        return save(path, chats) if path else dict(cancelled=True)
    if action == "chats_open":
        path = ask(lambda: app.filedialog.askopenfilename(parent=w._dlg_parent(), title="Import chats",
                                                          filetypes=[("DeskPilot chats", "*%s *.json" % SUFFIX)]))
        if not path:
            return dict(cancelled=True)
        with File(path) as file:
            w._chats_file = str(path)
            return dict(rows=compare(file.rows, ask(held)), name=Path(path).name)
    if action == "chats_add":
        if not getattr(w, "_chats_file", ""):
            raise ValueError("Choose the file again.")
        with File(w._chats_file) as file:
            new, made, missing = take(file, set(d["ids"]), Path(app.GEN_DIR))
        if not new:
            raise ValueError("Choose at least one chat.")
        def go():
            ids = add(w.chats, new)
            if not app.save_chats(w.chats):
                for cid in ids:
                    del w.chats["chats"][cid]
                w.chats["order"][:] = [k for k in w.chats["order"] if k not in ids]
                raise OSError("The chats could not be saved. Check the free disk space. Nothing was imported.")
            w._refresh_chat_list()
            w._chrome_dirty = True
            return ids
        try:
            ids = ask(go)
        except BaseException:
            discard(made)
            raise
        return dict(count=len(ids), missing=missing)
    raise ValueError("Unknown action.")
