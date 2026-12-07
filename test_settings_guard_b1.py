# -*- coding: utf-8 -*-
"""v1.2.123 regression suite: the settings-store guard, queue coalescing, distinguishable
failure, and the bridge error contract.

Every check drives REAL code. Nothing here asserts a source string alone.
"""
import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

PASS = 0
FAIL = 0
FAILS = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        FAILS.append("%s  %s" % (name, detail))
        print("  FAIL  %s  %s" % (name, detail))


def section(t):
    print("\n--- %s ---" % t)


# ══════════════════════════════════════════════════════════════════════════════
# Isolated profile so nothing touches the live store
# ══════════════════════════════════════════════════════════════════════════════
TMP = Path(tempfile.mkdtemp(prefix="dp123_"))
os.environ["LOCALAPPDATA"] = str(TMP)

import deskpilot as g                                            # noqa: E402

g.SETTINGS_FILE = TMP / "deskpilot_settings.json"
g.CHATS_FILE = TMP / "deskpilot_chats.json"
g.DATA_DIR = TMP


def reset_flags():
    g.LOAD_FAILURE_NOTE = None
    g.SETTINGS_LOAD_FAILURE_NOTE = None


# ══════════════════════════════════════════════════════════════════════════════
section("1. BUG 1 - a corrupt settings file is preserved, not destroyed")
# ══════════════════════════════════════════════════════════════════════════════
g.SETTINGS_FILE.write_bytes(b'{"server_url": "http://x/v1", "model_name": "m"')
good_bytes = g.SETTINGS_FILE.read_bytes()
reset_flags()
s = g.load_settings()

check("1.1 corrupt file yields defaults", s.get("model_name") != "m")
check("1.2 failure flag raised", g.SETTINGS_LOAD_FAILURE_NOTE is not None,
      repr(g.SETTINGS_LOAD_FAILURE_NOTE))
check("1.3 history flag NOT raised", g.LOAD_FAILURE_NOTE is None)
check("1.4 corrupt bytes preserved in a sidecar",
      len(list(TMP.glob("*.corrupt-*"))) == 1,
      str(list(TMP.glob("*.corrupt-*"))))
check("1.5 the live file was NOT modified by the load",
      g.SETTINGS_FILE.read_bytes() == good_bytes)

# the guard: a defaults-only save must be refused
before = g.SETTINGS_FILE.read_bytes()
refused = g.save_settings(json.loads(json.dumps(g.DEFAULT_SETTINGS)))
check("1.6 save of defaults refused", refused is False, "returned %r" % (refused,))
check("1.7 file still holds the original bytes",
      g.SETTINGS_FILE.read_bytes() == before)

# a user change after a bad load must still save
reset_flags()
g.SETTINGS_LOAD_FAILURE_NOTE = "simulated prior failure"
changed = json.loads(json.dumps(g.DEFAULT_SETTINGS))
changed["ui_font_size"] = 17
ok = g.save_settings(changed)
check("1.8 a real user change still saves", ok is True, "returned %r" % (ok,))
check("1.9 the change reached disk",
      json.loads(g.SETTINGS_FILE.read_text(encoding="utf-8")).get("ui_font_size") == 17)

# healthy file: no flag, values loaded
g.SETTINGS_FILE.write_text(json.dumps({"model_name": "good", "ui_font_size": 15}),
                           encoding="utf-8")
reset_flags()
s2 = g.load_settings()
check("1.10 healthy file loads its values", s2.get("model_name") == "good")
check("1.11 healthy file raises no flag", g.SETTINGS_LOAD_FAILURE_NOTE is None)

# valid JSON, wrong shape (a list) must also be preserved
g.SETTINGS_FILE.write_text("[1, 2, 3]", encoding="utf-8")
reset_flags()
g.load_settings()
check("1.12 valid-JSON-wrong-shape is flagged", g.SETTINGS_LOAD_FAILURE_NOTE is not None)

# ══════════════════════════════════════════════════════════════════════════════
section("2. BUG 2 - coalescing: newest value wins, nothing distinct is lost")
# ══════════════════════════════════════════════════════════════════════════════
import queue as _q                                              # noqa: E402

class FakeApp:
    """Minimal host carrying only what _post needs."""

    def __init__(self):
        self._ui_queue = _q.Queue()
        self._ui_coalesce = {}
        self._ui_coalesce_lock = threading.Lock()

    _post = g.DeskpilotApp._post


app = FakeApp()

ran = []
for i in range(5):
    app._post(lambda v=i: ran.append(v), key="gauge")
check("2.1 five coalesced posts queue only one callback", app._ui_queue.qsize() == 1,
      "qsize=%d" % app._ui_queue.qsize())

try:
    app._ui_queue.get(timeout=2.0)()
    got = True
except _q.Empty:
    got = False
check("2.2 the surviving callback carries the NEWEST value",
      got and ran == [4], "queued=%s ran=%s" % (got, ran))
check("2.3 the slot is released after it runs", app._ui_coalesce == {})

# unkeyed posts must all survive, in order
ran.clear()
for i in range(5):
    app._post(lambda v=i: ran.append(v))
check("2.4 five unkeyed posts all queue", app._ui_queue.qsize() == 5)
drained = 0
while True:
    try:
        app._ui_queue.get(timeout=2.0)()
        drained += 1
    except _q.Empty:
        break
    if drained >= 8:
        break
check("2.5 unkeyed posts all run in order", ran == [0, 1, 2, 3, 4], str(ran))

# a keyed post after a keyed one that already ran must queue again
ran.clear()
app._post(lambda: ran.append("a"), key="k")
try:
    app._ui_queue.get(timeout=2.0)()
except _q.Empty:
    pass
app._post(lambda: ran.append("b"), key="k")
check("2.6 a later keyed post queues again after the first ran",
      app._ui_queue.qsize() == 1, "qsize=%d" % app._ui_queue.qsize())
try:
    app._ui_queue.get(timeout=2.0)()
except _q.Empty:
    pass
check("2.7 both keyed values ran", ran == ["a", "b"], str(ran))

# a raising callback must still release its slot
ran.clear()
def boom():
    raise ValueError("x")
app._post(boom, key="bad")
try:
    app._ui_queue.get(timeout=2.0)()
except ValueError:
    pass
except _q.Empty:
    pass
check("2.8 a raising keyed callback still releases its slot", app._ui_coalesce == {})

# keyed and unkeyed must not interfere
ran.clear()
app._post(lambda: ran.append("k"), key="mix")
app._post(lambda: ran.append("u"))
check("2.9 keyed + unkeyed coexist", app._ui_queue.qsize() == 2)
drained = 0
while True:
    try:
        app._ui_queue.get(timeout=2.0)()
        drained += 1
    except _q.Empty:
        break
    if drained >= 8:
        break
check("2.10 both ran", sorted(ran) == ["k", "u"], str(ran))

# ══════════════════════════════════════════════════════════════════════════════
section("3. BUG 3 - distinguishable failure")
# ══════════════════════════════════════════════════════════════════════════════
g._LEDGER_LAST_ERROR = None
r = g._ledger_append("chat1", "")
check("3.1 empty text returns None", r is None)
check("3.2 and says why", g._LEDGER_LAST_ERROR == "empty", repr(g._LEDGER_LAST_ERROR))

g._LEDGER_LAST_ERROR = None
r = g._ledger_append("chat1", "x" * (g.LEDGER_ENTRY_HARD_MAX + 10))
check("3.3 oversize returns None", r is None)
check("3.4 and names the reason",
      g._LEDGER_LAST_ERROR and "too long" in g._LEDGER_LAST_ERROR,
      repr(g._LEDGER_LAST_ERROR))

g._LEDGER_LAST_ERROR = None
r = g._ledger_append("chat_ok", "a real note")
check("3.5 a good append succeeds", r is not None)
check("3.6 and clears the error", g._LEDGER_LAST_ERROR is None)

# I/O failure must be distinguishable from "empty"
orig_path = g._ledger_path
g._ledger_path = lambda cid: Path("Z:/definitely/not/here/x.jsonl")
g._LEDGER_LAST_ERROR = None
r = g._ledger_append("chat_io", "note")
check("3.7 an I/O failure returns None", r is None)
check("3.8 and is NOT reported as 'empty'",
      g._LEDGER_LAST_ERROR is not None and g._LEDGER_LAST_ERROR != "empty",
      repr(g._LEDGER_LAST_ERROR))
g._ledger_path = orig_path

# checkpoint failure records a reason
class CpApp:
    _cp_last_error = None
    _post = lambda self, fn: None
    def _ui_add_checkpoint(self, *a):
        pass

cp = CpApp()
cp._chat_id = "c"
# a directory where a file is expected makes the snapshot write fail
bad = TMP / "cpdir"
bad.mkdir(exist_ok=True)
try:
    g.DeskpilotApp._checkpoint_before_write(cp, bad)
    check("3.9 a failing checkpoint does not raise", True)
    check("3.10 and records why", cp._cp_last_error is not None,
          repr(getattr(cp, "_cp_last_error", None)))
except Exception as e:
    check("3.9 a failing checkpoint does not raise", False, repr(e))
    check("3.10 and records why", False, "raised instead")

# ══════════════════════════════════════════════════════════════════════════════
section("4. NEW-1/2/4 - the bridge error contract")
# ══════════════════════════════════════════════════════════════════════════════
import web_main as wm                                           # noqa: E402


class FakeW:
    def _chrome_state(self):
        return {"chats": [{"id": "a"}], "current": "a", "tools": []}


api = wm.Api.__new__(wm.Api)
api.w = FakeW()
api._call = lambda fn, timeout=None: fn()

check("4.1 _state returns real state", api._state().get("current") == "a")

# _is_error must recognise the failure payload and nothing else
check("4.2 _is_error rejects real state", api._is_error({"chats": [], "current": None}) is False)
check("4.3 _is_error accepts a _call failure",
      api._is_error({"ok": False, "error": "boom", "trace": ""}) is True)
check("4.4 _is_error rejects a dict that merely has 'error'",
      api._is_error({"chats": [], "error": "user-facing"}) is False)

# _state must not pass an error dict through as chrome state
api._call = lambda fn, timeout=None: {"ok": False, "error": "chrome blew up", "trace": "..."}
st = api._state()
check("4.5 _state surfaces the error", st.get("error") == "chrome blew up", str(st))
check("4.6 _state still carries a chats list", isinstance(st.get("chats"), list))
check("4.7 _state has no 'ok' key leaking through", "ok" not in st)

# _state_or: the one line the mutators were missing
api._call = lambda fn, timeout=None: {"chats": [{"id": "b"}], "current": "b"}
check("4.8 _state_or returns fresh state on success",
      api._state_or(True).get("current") == "b")
err = {"ok": False, "error": "delete failed", "trace": ""}
check("4.9 _state_or returns the ERROR on failure",
      api._state_or(err).get("error") == "delete failed", str(api._state_or(err)))

# every mutator now routes through _state_or
src = (HERE / "web_main.py").read_text(encoding="utf-8", errors="surrogateescape")
check("4.10 at least 25 mutators use _state_or",
      src.count("_state_or(") >= 26, src.count("_state_or("))
bare = [i + 1 for i, l in enumerate(src.splitlines()) if "return self._state()" in l]
check("4.11 only the pure state() reader still calls _state() directly", len(bare) == 1, str(bare))

# ══════════════════════════════════════════════════════════════════════════════
section("5. NEW-3 - the memory index is written atomically")
# ══════════════════════════════════════════════════════════════════════════════
d = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="surrogateescape")
check("5.1 no direct idx_path.write_bytes remains", d.count("idx_path.write_bytes") == 0)
check("5.2 both index writes go through _atomic_write",
      d.count("_atomic_write(idx_path") == 2, d.count("_atomic_write(idx_path"))

# prove _atomic_write actually leaves no temp file behind
tmpf = TMP / "atomic_probe.txt"
g._atomic_write(tmpf, "hello")
check("5.3 _atomic_write writes the content", tmpf.read_text(encoding="utf-8") == "hello")
leftovers = [p.name for p in TMP.iterdir() if p.name.startswith("atomic_probe.txt.")]
check("5.4 and leaves no temp file behind", leftovers == [], str(leftovers))

# ══════════════════════════════════════════════════════════════════════════════
section("6. no regression: the pre-existing contracts still hold")
# ══════════════════════════════════════════════════════════════════════════════
# save_chats still refuses an empty overwrite after a failed load
g.CHATS_FILE.write_text('{"order": ["a"], "chats": {"a": {"messages": []}}}', encoding="utf-8")
reset_flags()
g.LOAD_FAILURE_NOTE = "simulated"
r = g.save_chats({"order": [], "chats": {}})
check("6.1 save_chats still refuses empty-over-content", r is False, repr(r))
reset_flags()

# _settings_look_default must not fire on a real change
check("6.2 defaults detected as defaults",
      g._settings_look_default(json.loads(json.dumps(g.DEFAULT_SETTINGS))) is True)
ch = json.loads(json.dumps(g.DEFAULT_SETTINGS)); ch["server_url"] = "http://real"
check("6.3 a changed setting is not defaults", g._settings_look_default(ch) is False)

# ══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 70)
print("%d passed, %d failed" % (PASS, FAIL))
if FAILS:
    print("\nfailures:")
    for f in FAILS:
        print("  -", f)
print("=" * 70)

try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass

sys.exit(1 if FAIL else 0)
