"""Transactional per-chat storage and an atomic, backwards-compatible JSON snapshot."""
import hashlib
import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from desktop_runtime import event


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def document(order, rows):
    return '{"order":'+order+',"chats":{'+','.join(encode(k)+':'+v for k,v in rows.items())+'}}'


def file_hash(path):
    if not path.exists():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as src:
        for part in iter(lambda: src.read(1024*1024), b""):
            h.update(part)
    return h.hexdigest()


class Store:
    def __init__(self, path, write):
        self.path = Path(path)
        self.db = self.path.with_suffix(".sqlite3")
        self.write = write
        self.guard = threading.RLock()
        self.writer = threading.Lock()
        self.rows = {}
        self.order = "[]"
        self.revision = ""
        self.mirrored = ""
        self.error = ""
        self.worker = None

    def connect(self):
        con = sqlite3.connect(str(self.db), timeout=8)
        con.execute("PRAGMA synchronous=FULL")
        return con

    def load(self, legacy):
        """Called under the profile lock before other writers start."""
        with self.guard, closing(self.connect()) as con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError("Unsupported conversation database version")
            with con:
                con.execute("CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
                con.execute("CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY, sequence TEXT, revision TEXT, mirror TEXT, source TEXT)")
                con.execute("PRAGMA user_version=1")
            meta = con.execute("SELECT sequence,revision,mirror,source FROM state WHERE id=1").fetchone()
            source = file_hash(self.path)
            if meta:
                self.order, self.revision, self.mirrored, previous = meta
                self.rows = dict(con.execute("SELECT id,body FROM conversations"))
                order = json.loads(self.order)
                if not isinstance(order, list) or set(order) != set(self.rows) or not self.revision:
                    raise ValueError("Conversation index is incomplete")
                pending = self.mirrored != self.revision
                if source and source != previous and not pending:
                    # An older release or a manual restore changed the compatibility file.
                    # Preserve the previous database before adopting any valid replacement.
                    data = legacy()
                    if not data["chats"] and self.rows:
                        raise ValueError("An empty JSON file conflicts with stored conversations")
                    backup = self.db.with_name(self.db.name+".before-import-"+uuid.uuid4().hex[:10])
                    with closing(sqlite3.connect(str(backup))) as dest:
                        con.backup(dest)
                    self.save(data, imported=source)
                    event("history.external_import", count=len(self.rows))
                    return data
                data = {"order":order, "chats":{k:json.loads(v) for k,v in self.rows.items()}}
                if pending or not source:
                    # Crash between commit and snapshot. Preserve a conflicting file separately.
                    if source and source != previous and source != digest(self.snapshot()):
                        import shutil
                        shutil.copy2(self.path, self.path.with_name(self.path.name+".conflict-"+uuid.uuid4().hex[:10]))
                    self.mirrored = ""
                    self.schedule()
                event("history.loaded", count=len(self.rows))
                return data
            if con.execute("SELECT 1 FROM conversations LIMIT 1").fetchone():
                raise ValueError("Missing conversation metadata")
            data = legacy()
            if source and file_hash(self.path) != source:
                raise RuntimeError("History changed during migration")
            if source:
                import shutil
                backup = self.path.with_name(self.path.name+".before-sqlite")
                if not backup.exists():
                    shutil.copy2(self.path, backup)
                    if file_hash(backup) != source:
                        raise OSError("Could not verify the migration backup")
            self.save(data, imported=source)
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Conversation migration failed verification")
            event("history.migrated", count=len(self.rows))
            return data

    def save(self, data, imported=None):
        # Callers mutate nested messages in place. Object identity is not a dirty flag.
        with self.guard:
            rows = {}
            changed = []
            for key, chat in data["chats"].items():
                if not isinstance(key, str) or not isinstance(chat, dict):
                    raise ValueError("Unexpected conversation record")
                body = encode(chat)
                prior = self.rows.get(key)
                if prior != body:
                    changed.append((key, body))
                rows[key] = prior if prior == body else body
            order = list(dict.fromkeys(k for k in data["order"] if k in rows))
            listed = set(order)
            order.extend(k for k in rows if k not in listed)
            sequence = encode(order)
            removed = self.rows.keys() - rows.keys()
            if imported is None and not changed and not removed and sequence == self.order:
                if self.error:
                    self.schedule()
                return
            revision = uuid.uuid4().hex
            with closing(self.connect()) as con, con:
                con.executemany("INSERT OR REPLACE INTO conversations VALUES(?,?)", changed)
                con.executemany("DELETE FROM conversations WHERE id=?", ((k,) for k in removed))
                if imported is not None:
                    if dict(con.execute("SELECT id,body FROM conversations")) != rows:
                        raise ValueError("Conversation read-back mismatch")
                    con.execute("INSERT OR REPLACE INTO state VALUES(1,?,?,?,?)",
                                (sequence,revision,revision,imported))
                else:
                    con.execute("UPDATE state SET sequence=?, revision=? WHERE id=1",(sequence,revision))
                    if not con.execute("SELECT changes()").fetchone()[0]:
                        raise RuntimeError("Conversation database not initialized")
            self.order, self.rows, self.revision = sequence, rows, revision
            if imported is not None:
                self.mirrored = revision
            else:
                self.schedule()

    def snapshot(self):
        with self.guard:
            rows, order = self.rows, self.order
        return document(order, rows)

    def schedule(self):
        with self.guard:
            if self.worker is None:
                self.worker = threading.Thread(target=self.background, name="history-mirror", daemon=True)
                self.worker.start()

    def background(self):
        while True:
            time.sleep(.7)
            try:
                self.flush()
            except Exception as exc:
                event("history.mirror_failed", exc)
                with self.guard:
                    self.error = type(exc).__name__
                    self.worker = None
                return
            with self.guard:
                if self.revision == self.mirrored:
                    self.worker = None
                    return

    def flush(self):
        with self.writer:
            with self.guard:
                rev = self.revision
                if rev == self.mirrored:
                    return
                order, rows = self.order, self.rows
            text = document(order, rows)
            self.write(self.path,text)
            with closing(self.connect()) as con, con:
                con.execute("UPDATE state SET mirror=?,source=? WHERE id=1",(rev,digest(text)))
            with self.guard:
                self.mirrored, self.error = rev, ""
