# -*- coding: utf-8 -*-
r"""v1.2.122: the sidebar selection mirror must never disagree with the active chat.

THE BUG THE OWNER REPORTED
    "When I create a new chat, click on it in the chat list, then click the pencil to
     edit the name it brings up the previous chat I was on and wants to rename that one
     and not the new chat."

WHY IT HAPPENED
    selected_chat_id() reads the listbox selection FIRST and only falls back to
    current_chat_id, because in the Tk build the highlighted row IS the rename/delete
    target. load_chat() set current_chat_id and NOTHING else. new_chat() refreshes the
    list before switching (and new chats insert at order[0]), so afterwards the sidebar
    highlighted the new chat while the mirror still pointed at row 1 = the previous one.
    rename_chat()/delete_chat() take no cid - they re-derive the target from the mirror.

    Clicking the new row could not repair it: load_chat() early-returns when the chat is
    already current. That is why the fix syncs on BOTH paths.

    The same defect sat under the X button, where it would have DELETED the previous
    chat. Api.delete_chat's comment even claimed load_chat() selected first; it did not.

Run:  py -3 test_chat_selection_sync.py
"""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import deskpilot as app

N = 0
FAILS = []


def check(label, got, want):
    global N
    N += 1
    if got != want:
        FAILS.append("%s: got %r want %r" % (label, got, want))
        # "FAIL" at COLUMN 0 and the summary containing "passed," are the harness
        # contract: _negative_control.run() filters l.startswith("FAIL") on the
        # UNSTRIPPED line and greps "passed,". Indenting these made every control
        # report `red ()` - an empty report is indistinguishable from a vacuous one.
        print("FAIL %s\n        got  %r\n        want %r" % (label, got, want))


def ok(label, cond):
    check(label, bool(cond), True)


# ── isolate BEFORE construction (test_web_shell.py's contract) ─────────────
def build():
    tmp = Path(tempfile.mkdtemp(prefix="selsync_"))
    seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
    seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model",
                 "api_key": "", "window_geometry": "1280x800+100+100"})
    (tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
    app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
    app.CHATS_FILE = tmp / "deskpilot_chats.json"
    app.DATA_DIR = tmp
    app.BACKUP_DIR = tmp / "backups"

    app.fetch_model_info = lambda *a, **k: []
    app.loaded_model_ids = lambda e: []
    app.normalize_model_name = lambda w, e: (w, "exact")

    import web_main
    web_main.WebApp._mcp_connect_all = lambda self: None
    web_main.WebApp._refresh_ctx_topbar = lambda self: None
    return web_main.WebApp()


w = build()


def title(cid):
    return w.chats["chats"].get(cid, {}).get("title")


def mirror():
    """What selected_chat_id() would resolve rename/delete against."""
    return w.selected_chat_id()


# ── seed: ALPHA is a real conversation the user was working in ─────────────
A = w.chats["order"][0]
w.chats["chats"][A]["title"] = "ALPHA"
w.chats["chats"][A]["messages"] = [{"role": "user", "content": "hi"}]
w.load_chat(A)
w._refresh_chat_list()          # send_message() does this; it is what puts the mirror on A
check("starting mirror is ALPHA", mirror(), A)

# ══════════════════════════════════════════════════════════════════════════
print("\n[1] the reported sequence: new chat -> click it -> pencil")

w.new_chat()
NEW = w.current_chat_id
ok("new_chat switched current_chat_id", NEW != A)
check("mirror follows the new chat", mirror(), NEW)
check("new chat is at the top of the list", w.chats["order"][0], NEW)

# clicking the row: load_chat early-returns (already current) - it must still sync
w.load_chat(NEW)
check("clicking the row keeps the mirror on it", mirror(), NEW)

# the pencil: rename_chat() takes NO cid, it re-derives from the mirror
asked = {}


def fake_askstring(title="", prompt="", initialvalue="", **k):
    asked["initial"] = initialvalue      # rename_chat passes initialvalue=, not initial=
    return "Renamed New Chat"


_real_ask = app.simpledialog.askstring
app.simpledialog.askstring = fake_askstring
try:
    w.rename_chat()
finally:
    app.simpledialog.askstring = _real_ask

check("dialog prefilled with the NEW chat's name", asked.get("initial"), "New Chat")
check("the NEW chat was renamed", title(NEW), "Renamed New Chat")
check("ALPHA kept its name (the bug renamed this)", title(A), "ALPHA")

# ══════════════════════════════════════════════════════════════════════════
print("\n[2] the same defect under the X button (would have deleted the wrong chat)")

w.load_chat(A)
B = w.chats["order"][0] if w.chats["order"][0] != A else w.chats["order"][1]
if B == NEW:
    B = A
# make a third chat, select it, and delete it while ALPHA was the last one loaded
w.new_chat()
C = w.current_chat_id
w.chats["chats"][C]["title"] = "CHARLIE"
w.chats["chats"][C]["messages"] = [{"role": "user", "content": "c"}]
w.load_chat(A)                       # back to ALPHA
w.load_chat(C)                       # then click CHARLIE
check("mirror on CHARLIE before delete", mirror(), C)

_confirmed = {}
_real_yes = app.messagebox.askyesno


def fake_yesno(title="", message="", **k):
    _confirmed["message"] = message
    return True                      # owner confirms; the test asserts WHICH chat died


app.messagebox.askyesno = fake_yesno
try:
    w.delete_chat()
finally:
    app.messagebox.askyesno = _real_yes

ok("CHARLIE is gone", C not in w.chats["chats"])
ok("ALPHA survived (the bug would have deleted this)", A in w.chats["chats"])
ok("the confirmation named CHARLIE", "CHARLIE" in (_confirmed.get("message") or ""))

# ══════════════════════════════════════════════════════════════════════════
print("\n[3] invariant: after any load_chat(cid), the mirror points at cid")

# section [2] DELETES a chat - and when the bug is present it deletes ALPHA, the very
# chat this section was going to reuse. Deriving state instead of assuming A survived is
# what lets the suite reach its summary line on a broken tree; a suite that crashes
# mid-run reports red with an EMPTY summary, indistinguishable from a vacuous control.
# (An earlier attempt wrote `= "ALPHA" if A in ... else None`, which guards the VALUE
# and still KeyErrors on the subscript.)
if A not in w.chats["chats"]:
    w.new_chat()
    A = w.current_chat_id
w.chats["chats"][A]["title"] = "ALPHA"
while len(w.chats["order"]) < 4:
    w.new_chat()
ids = [c for c in w.chats["order"] if c in w.chats["chats"]][:4]
ok("have at least 3 chats to cycle", len(ids) >= 3)
for cid in ids:
    w.load_chat(cid)
    check("load_chat(%s) -> mirror" % cid[:6], mirror(), cid)
# and again in reverse, which is where the early-return path is exercised
for cid in reversed(ids):
    w.load_chat(cid)
    check("reverse load_chat(%s) -> mirror" % cid[:6], mirror(), cid)
# force=True must agree with force=False
for cid in ids:
    w.load_chat(cid, force=True)
    check("force load_chat(%s) -> mirror" % cid[:6], mirror(), cid)

# ══════════════════════════════════════════════════════════════════════════
print("\n[4] with a search filter active (_chat_visible != chats['order'])")

w.chats["chats"][A]["title"] = "ZEBRA-UNIQUE-TITLE"
if ids and ids[-1] in w.chats["chats"] and ids[-1] != A:
    w.chats["chats"][ids[-1]]["title"] = "UNIQUE-SEARCH-TARGET"
else:
    w.new_chat()
    ids[-1] = w.current_chat_id
    w.chats["chats"][ids[-1]]["title"] = "UNIQUE-SEARCH-TARGET"
app.save_chats(w.chats)
# The real setter is the search Entry plus _on_chat_search(); there is no
# _set_chat_search_query() - asserting against a method that does not exist is how a
# test passes while testing nothing.
w.chat_search.delete(0, "end")
w.chat_search.insert(0, "UNIQUE")
w._on_chat_search()
vis = list(w._chat_visible)
ok("filter narrowed the visible list", 0 < len(vis) < len(w.chats["order"]))
for cid in vis:
    w.load_chat(cid)
    check("filtered mirror resolves correctly", mirror(), cid)
    idx = w.chat_list.curselection()
    ok("mirror row is inside the filtered list", idx and idx[0] < len(vis))
    check("mirror row maps back to cid", vis[idx[0]], cid)
w.chat_search.delete(0, "end")
w._on_chat_search()
check("search cleared", w._chat_search_query(), "")

# ══════════════════════════════════════════════════════════════════════════
print("\n[5] Tk drag/reorder path still selects what it is told (non-regression)")

w._refresh_chat_list(select_cid=A)
check("select_cid=A honoured", mirror(), A)
other = [c for c in w._chat_visible if c != A]
if other:
    w._refresh_chat_list(select_cid=other[0])
    check("select_cid=<other> honoured", mirror(), other[0])
    w.load_chat(A)
    check("load_chat reclaims the mirror after a drag-select", mirror(), A)

# ══════════════════════════════════════════════════════════════════════════
print("\n[6] degenerate inputs must not crash or mis-target")

w.load_chat("does-not-exist")
ok("unknown cid: current_chat_id unchanged", w.current_chat_id in w.chats["chats"])
check("unknown cid: mirror still resolves to a real chat", mirror() in w.chats["chats"], True)

src = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="surrogateescape")
ok("the sync helper exists", "def _sync_list_selection(" in src)
# two call sites in load_chat: the early-return path and the normal path. Exactly two -
# a third would mean a path was added without being reasoned about.
ok("load_chat syncs on BOTH paths",
   src.count("self._sync_list_selection(cid)") == 2)

print("\n" + "=" * 62)
print("%d passed, %d failed" % (N - len(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
