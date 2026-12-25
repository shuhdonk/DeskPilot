"""Transactional per-chat storage and a JSON copy that older versions and backups can read.

A save must not stop the window. The window needs Python's lock for every message from the page, and
encoding a long history takes it for as long as the encoder runs. So a save encodes only what changed,
archived messages are kept apart from their chat and written once, and the JSON copy is put together
from the database in small pieces when there has been no change for a while."""
import hashlib
import json
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from desktop_runtime import event

ARCHIVE = "compaction_archive"
QUIET, LATEST = 60, 600         # seconds: write the JSON copy after this long without a change, and no later than this
COPIES = 1000                   # how many written copies stay known by their hash
DICT, LIST, TRUE, FALSE, FLOAT = (object() for _ in range(5))


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(body):
    return hashlib.sha256(body).hexdigest()


def file_hash(path):
    if not path.exists():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as src:
        for part in iter(lambda: src.read(1024*1024), b""):
            h.update(part)
    return h.hexdigest()


def trace(value):
    """Everything in `value`, flat. Equal traces mean equal JSON.

    Chats are changed in place, so neither identity nor a flag says whether one changed. Comparing two
    traces takes next to no time, because a text that is still the same object is not read. Python's ==
    calls 1, 1.0 and True equal, so floats and booleans are marked. extend() copies a container in one
    step: another thread that changes it meanwhile cannot break the loop."""
    out, todo = [], [value]
    add, pop, more = out.append, todo.pop, todo.extend
    while todo:
        x = pop()
        kind = type(x)
        if kind is str:
            add(x)
        elif isinstance(x, dict):
            add(DICT)
            add(len(x))
            out.extend(x)
            more(x.values())
        elif isinstance(x, (list, tuple)):
            add(LIST)
            add(len(x))
            more(x)
        elif kind is bool:
            add(TRUE if x else FALSE)
        elif kind is float:
            add(FLOAT)
            add(x)
        else:
            add(x)
    return out


def split(chat):
    """The chat without its archived events, and those events (None: it has no list of them)."""
    rest = dict(chat)
    if isinstance(rest.get(ARCHIVE), list):
        return rest, list(rest.pop(ARCHIVE))
    return rest, None


class Store:
    def __init__(self, path, write):
        self.path = Path(path)
        self.db = self.path.with_suffix(".sqlite3")
        self.write = write
        self.guard = threading.RLock()
        self.writer = threading.Lock()
        self.seen = {}          # chat -> (trace of the chat, [trace of each archived event] or None) as last saved
        self.order = "[]"
        self.revision = ""
        self.mirrored = ""
        self.error = ""
        self.worker = None
        self.notes = []         # what the user has to know about the history, shown once at start
        self.changed = self.waiting = 0.0       # the last change, and the first one the JSON copy lacks

    @property
    def count(self):
        return len(self.seen)

    def connect(self):
        con = sqlite3.connect(str(self.db), timeout=8)
        con.execute("PRAGMA synchronous=FULL")
        return con

    # ── opening ──────────────────────────────────────────────────────────
    def load(self, legacy):
        """Called under the profile lock before other writers start."""
        self.notes = []
        with self.guard, closing(self.connect()) as con:
            # The version stays 1: older releases refuse any other. They keep their history in `conversations`
            # and `state`. Finding neither, they start from the JSON copy, and add their tables next to these.
            if con.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise RuntimeError("Unsupported conversation database version")
            con.execute("PRAGMA journal_mode=WAL")      # a save need not wait while the JSON copy is read
            with con:
                con.execute("CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY, body TEXT NOT NULL,"
                            " archived INTEGER, messages INTEGER NOT NULL, sum TEXT NOT NULL)")
                con.execute("CREATE TABLE IF NOT EXISTS archive(chat TEXT NOT NULL, n INTEGER NOT NULL,"
                            " body TEXT NOT NULL, sum TEXT NOT NULL, PRIMARY KEY(chat,n))")
                con.execute("CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, sequence TEXT, revision TEXT, mirror TEXT, source TEXT)")
                con.execute("CREATE TABLE IF NOT EXISTS copies(hash TEXT PRIMARY KEY, chats INTEGER, messages INTEGER)")
                con.execute("PRAGMA user_version=1")
            source = file_hash(self.path)
            older = self._older(con)
            meta = con.execute("SELECT sequence,revision,mirror,source FROM history WHERE id=1").fetchone()
            if older:
                return self._take_over(con, older, meta, legacy, source)
            if meta:
                return self._open(con, meta, legacy, source)
            data = legacy()
            if source and file_hash(self.path) != source:
                raise RuntimeError("History changed during migration")
            if source:
                backup = self.path.with_name(self.path.name+".before-sqlite")
                if not backup.exists():
                    shutil.copy2(self.path, backup)
                    if file_hash(backup) != source:
                        raise OSError("Could not verify the migration backup")
            self._adopt(con, data, source, bool(source))
            event("history.migrated", count=self.count)
            return data

    @staticmethod
    def _older(con):
        """What an older release left here. It wrote last: this one removes these tables when it takes over."""
        names = {n for n, in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"conversations", "state"} & names:
            return None
        meta = con.execute("SELECT sequence,revision,mirror,source FROM state WHERE id=1").fetchone() if "state" in names else None
        if not meta and "conversations" in names and con.execute("SELECT 1 FROM conversations LIMIT 1").fetchone():
            raise ValueError("Missing conversation metadata")
        return meta

    def _take_over(self, con, older, meta, legacy, source):
        sequence, revision, mirrored, previous = older
        order = json.loads(sequence)
        rows = dict(con.execute("SELECT id,body FROM conversations"))
        if not isinstance(order, list) or set(order) != set(rows) or not revision:
            raise ValueError("Conversation index is incomplete")
        current = mirrored == revision and bool(source)
        if current and source != previous:
            data = self._from_file(legacy, rows)
        else:
            data = {"order":order, "chats":{k:json.loads(v) for k,v in rows.items()}}
            if source and source != previous:
                self._keep_conflict()
        del rows
        kept = self._backup(con, ".before-import-"+uuid.uuid4().hex[:10] if meta else ".before-1.4.2")
        if meta and meta[1] != meta[2]:
            self.notes.append("DeskPilot had stopped unexpectedly, and an older version was used after that. It did not know the last changes "
                              "from before the stop. The history with those changes is kept as "+kept.name+".")
        self._adopt(con, data, source, current)
        event("history.taken_over", count=self.count)
        return data

    def _open(self, con, meta, legacy, source):
        self.order, self.revision, self.mirrored, previous = meta
        order = json.loads(self.order)
        chats, damaged = {}, []
        for key, body, archived, total in con.execute("SELECT id,body,archived,sum FROM chats").fetchall():
            chat, sound = json.loads(body), digest(body.encode()) == total
            if archived is not None:
                events = con.execute("SELECT n,body,sum FROM archive WHERE chat=? ORDER BY n", (key,)).fetchall()
                if [n for n, _, _ in events] != list(range(archived)):
                    raise ValueError("Archived messages are incomplete")
                chat[ARCHIVE] = [json.loads(b) for _, b, _ in events]
                sound = sound and all(digest(b.encode()) == s for _, b, s in events)
            chats[key] = chat
            if not sound:
                damaged.append(key)
        if not isinstance(order, list) or set(order) != set(chats) or not self.revision:
            raise ValueError("Conversation index is incomplete")
        pending = self.mirrored != self.revision
        if source and source != previous and not pending:
            # An older release or a manual restore changed the compatibility file.
            # Preserve the previous database before adopting any valid replacement.
            data = self._from_file(legacy, chats)
            self._backup(con, ".before-import-"+uuid.uuid4().hex[:10])
            self._adopt(con, data, source, True)
            event("history.external_import", count=self.count)
            return data
        data = {"order":order, "chats":chats}
        self.seen = {k:self._traces(c) for k, c in chats.items() if k not in damaged}
        if pending or not source:
            # Stopped between a save and the copy. Preserve a conflicting file separately.
            if source and source != previous:
                last = con.execute("SELECT hash FROM copies ORDER BY rowid DESC LIMIT 1").fetchone()
                if con.execute("SELECT 1 FROM copies WHERE hash=?", (source,)).fetchone():
                    where = ""
                else:
                    where = " It is kept as "+self._keep_conflict().name+"."
                if where or last != (source,):           # not just the copy that was being finished at the stop
                    self.notes.append(self.path.name+" was changed from outside after DeskPilot had stopped unexpectedly. It was not used, "
                                      "because newer chats were stored here."+where+" To restore an earlier history, close DeskPilot normally first.")
                with con:
                    con.execute("UPDATE history SET source=? WHERE id=1", (source,))     # once is enough
            self.mirrored = ""
            self.schedule()
        if damaged:
            kept = self._backup(con, ".damaged-"+uuid.uuid4().hex[:10])
            self.notes.append("A part of the stored history was damaged, probably by a disk error. These chats can contain wrong text: "
                              + ", ".join('"%s"' % (chats[k].get("title") or k) for k in damaged[:8])+(" and others" if len(damaged) > 8 else "")
                              + ". The history as it was found is kept as "+kept.name+".")
            event("history.damaged", count=len(damaged))
            self.save(data)                              # what could be read, with sums that fit again
        event("history.loaded", count=self.count)
        return data

    @staticmethod
    def _from_file(legacy, stored):
        data = legacy()
        if not data["chats"] and stored:
            raise ValueError("An empty JSON file conflicts with stored conversations")
        return data

    def _keep_conflict(self):
        kept = self.path.with_name(self.path.name+".conflict-"+uuid.uuid4().hex[:10])
        shutil.copy2(self.path, kept)
        return kept

    def _backup(self, con, suffix):
        """The whole database as it was. Complete or not there: it gets its name last."""
        target = self.db.with_name(self.db.name+suffix)
        if target.exists():
            target = target.with_name(target.name+"-"+uuid.uuid4().hex[:10])
        part = target.with_name(target.name+".part")
        try:
            with closing(sqlite3.connect(str(part))) as dest:
                con.backup(dest)
            part.replace(target)
            return target
        finally:
            part.unlink(missing_ok=True)

    def _adopt(self, con, data, source, current):
        """Replace everything stored with `data`, in one transaction, and read it back. `source`: the hash of the
        JSON file; `current`: that file holds the same."""
        with con:
            con.execute("BEGIN IMMEDIATE")      # sqlite3 starts none by itself for a DROP, which then would be final at once
            con.execute("DROP TABLE IF EXISTS conversations")       # first: what follows then takes up the space they free
            con.execute("DROP TABLE IF EXISTS state")
            for table in ("chats", "archive", "history"):
                con.execute("DELETE FROM "+table)
            seen, order = self._put(con, data, {})
            sums = [(b, s) for t in ("chats", "archive") for b, s in con.execute("SELECT CAST(body AS BLOB),sum FROM "+t)]
            if any(digest(b) != s for b, s in sums) or len(sums) != sum(1+len(e or ()) for _, e in seen.values()):
                raise ValueError("Conversation read-back mismatch")
            revision = uuid.uuid4().hex
            con.execute("INSERT INTO history VALUES(1,?,?,?,?)", (order, revision, revision if current else "", source))
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Conversation migration failed verification")
        self.seen, self.order, self.revision = seen, order, revision
        self.mirrored = revision if current else ""
        if not current:
            self.schedule()

    # ── saving ───────────────────────────────────────────────────────────
    @staticmethod
    def _traces(chat):
        rest, events = split(chat)
        return trace(rest), None if events is None else [trace(e) for e in events]

    def _put(self, con, data, before):
        """Write what differs from `before`. Returns the new traces and the order."""
        seen = {}
        for key, chat in list(data["chats"].items()):       # chats come and go meanwhile
            if not isinstance(key, str) or not isinstance(chat, dict):
                raise ValueError("Unexpected conversation record")
            rest, events = split(chat)
            old_rest, old_events = before.get(key, (None, None))
            count = None if events is None else len(events)
            had = None if old_events is None else len(old_events)
            now = trace(rest)
            if now != old_rest or count != had:
                body = encode(rest)
                messages = rest.get("messages")
                con.execute("INSERT OR REPLACE INTO chats VALUES(?,?,?,?,?)",
                            (key, body, count, len(messages) if isinstance(messages, list) else 0, digest(body.encode())))
                now = self._settled(now, rest)
            marks = None if events is None else []
            for n, entry in enumerate(events or ()):
                mark = trace(entry)
                if n >= (had or 0) or mark != old_events[n]:
                    body = encode(entry)
                    con.execute("INSERT OR REPLACE INTO archive VALUES(?,?,?,?)", (key, n, body, digest(body.encode())))
                    mark = self._settled(mark, entry)
                marks.append(mark)
            if (had or 0) > (count or 0):
                con.execute("DELETE FROM archive WHERE chat=? AND n>=?", (key, count or 0))
            seen[key] = (now, marks)
        for key in before.keys() - seen.keys():
            con.execute("DELETE FROM chats WHERE id=?", (key,))
            con.execute("DELETE FROM archive WHERE chat=?", (key,))
        order = list(dict.fromkeys(k for k in data["order"] if k in seen))
        listed = set(order)
        order.extend(k for k in seen if k not in listed)
        return seen, encode(order)

    @staticmethod
    def _settled(mark, value):
        """The trace, unless another thread changed the value while it was encoded: then None, and the next save writes it again."""
        return mark if trace(value) == mark else None

    def save(self, data):
        with self.guard, closing(self.connect()) as con, con:
            seen, order = self._put(con, data, self.seen)
            if not con.total_changes and order == self.order:
                self.seen = seen
                if self.error:
                    self.schedule()
                return
            revision = uuid.uuid4().hex
            if not con.execute("UPDATE history SET sequence=?, revision=? WHERE id=1", (order, revision)).rowcount:
                raise RuntimeError("Conversation database not initialized")
            con.commit()
            self.seen, self.order, self.revision = seen, order, revision
            self.schedule()

    # ── the JSON copy ────────────────────────────────────────────────────
    def schedule(self):
        with self.guard:
            self.changed = time.monotonic()
            self.waiting = self.waiting or self.changed
            if self.worker is None:
                self.worker = threading.Thread(target=self.background, name="history-mirror", daemon=True)
                self.worker.start()

    def due(self):
        """Seconds until the copy should be written."""
        with self.guard:
            return min(self.changed+QUIET, self.waiting+LATEST)-time.monotonic()

    def background(self):
        while True:
            wait = self.due()
            if wait > 0:
                time.sleep(min(wait, 5))
                continue
            try:
                self.flush()
            except Exception as exc:
                event("history.mirror_failed", exc)
                with self.guard:
                    self.error = type(exc).__name__
                    self.worker = None
                    self.waiting = time.monotonic()      # try again some time after the next save, not with each one
                return
            with self.guard:
                if self.revision == self.mirrored:
                    self.worker = None
                    return

    def _pieces(self, con, order, seal, size):
        """The JSON copy, one row at a time and as bytes: neither reading nor hashing them takes Python's lock for long."""
        def checked(body, total):
            if digest(body) != total:
                raise ValueError("A stored conversation is damaged")
            return body
        def parts():
            yield b'{"order":'+order.encode()+b',"chats":{'
            comma = b""
            for key, in con.execute("SELECT id FROM chats ORDER BY rowid").fetchall():
                body, archived, total = con.execute("SELECT CAST(body AS BLOB),archived,sum FROM chats WHERE id=?", (key,)).fetchone()
                checked(body, total)
                yield comma+encode(key).encode()+b":"
                comma = b","
                if archived is None:
                    yield body
                    continue
                yield body[:-1]+(b"," if len(body) > 2 else b"")+encode(ARCHIVE).encode()+b":["
                found = 0
                for part, total in con.execute("SELECT CAST(body AS BLOB),sum FROM archive WHERE chat=? ORDER BY n", (key,)):
                    yield (b"," if found else b"")+checked(part, total)
                    found += 1
                if found != archived:
                    raise ValueError("Archived messages are incomplete")
                yield b"]}"
            yield b"}}"
        for piece in parts():
            seal.update(piece)
            yield piece
        with closing(self.connect()) as own, own:       # known before the file gets its name: a stop in between must not look like a foreign file
            own.execute("INSERT OR REPLACE INTO copies VALUES(?,?,?)", (seal.hexdigest(), *size))
            own.execute("DELETE FROM copies WHERE rowid<=(SELECT max(rowid) FROM copies)-?", (COPIES,))

    def flush(self):
        """Bring the JSON copy up to date now."""
        with self.writer:
            with self.guard:
                if self.revision == self.mirrored:
                    return
                started = time.monotonic()
            seal = hashlib.sha256()
            with closing(self.connect()) as con:
                con.execute("BEGIN")                     # one state of the history, whatever is saved meanwhile
                order, rev = con.execute("SELECT sequence,revision FROM history WHERE id=1").fetchone()
                chats, messages = con.execute("SELECT count(*),total(messages) FROM chats").fetchone()
                self.write(self.path, self._pieces(con, order, seal, (chats, int(messages))))
                con.rollback()
                with con:
                    con.execute("UPDATE history SET mirror=?,source=? WHERE id=1", (rev, seal.hexdigest()))
            with self.guard:
                self.mirrored, self.error = rev, ""
                self.waiting = 0.0 if rev == self.revision else max(self.waiting, started)

    def known(self, payload):
        """(chats, messages) if these bytes are a copy written here, else None. Saves reading all of it as JSON."""
        with closing(self.connect()) as con:
            return con.execute("SELECT chats,messages FROM copies WHERE hash=?", (digest(payload),)).fetchone()
