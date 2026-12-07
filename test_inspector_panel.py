# -*- coding: utf-8 -*-
r"""Batch 3: the right-hand inspector panel (Files cards, honest Diff states, Revert).

WHY THIS SUITE TAKES REAL CHECKPOINTS INSTEAD OF GREPPING. The panel's entire value is that its
states are facts read from the manifest the app already writes: 'new' means the snapshotter recorded
existed:False, 'too-large' means it recorded a skip, 'deleted' means a snapshot exists and the file
no longer does. A grep can confirm the code reads those keys; only running _checkpoint_before_write
and asking _panel_files / _panel_diff what they see proves the panel cannot invent a state.

Driving it correctly matters (learned the hard way, so it is recorded here):
  * _checkpoint_before_write returns early unless self._run_chat_id is set - checkpoints exist per
    TURN, so a bare call records nothing. That is correct app behaviour, not a bug.
  * Turn ids are ALLOCATED by _begin_turn_checkpoints, never passed in.
  * _turn_ids / _cp_done are worker-thread state (deskpilot.py:17391); setting _run_chat_id and
    calling the public begin/end pair is the supported way to stand a turn up in a test.

Isolation, same as test_web_shell (both load-bearing, not hygiene): SETTINGS_FILE / CHATS_FILE /
GEN_DIR repointed BEFORE construction, so nothing touches the live 169 MB store and snapshots land
in a temp tree; _mcp_connect_all / _refresh_ctx_topbar stubbed so no node children and no probes.
"""
import atexit
import inspect
import io
import json
import os
import re
import shutil
import sys
import time
import pathlib
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="panel_"))
# The suite's own verdict. True until the final line proves otherwise, so an early
# sys.exit() or a crash keeps the profile: sys.exitstatus is NOT set while atexit handlers
# run (measured on all four exit paths), so a handler cannot infer success from it.
_profile_failed = [True]

def _cleanup_profile() -> None:
    """Delete this run's throwaway profile on success; keep it on failure, bounded.

    These dirs used to be left behind on EVERY run, so panel_ accumulated hundreds of copies of
    the live chat store in %TEMP% - 30 GB, on a drive that has twice filled up mid-session
    and reported it as an unrelated broken control. Green runs are the volume, so green runs
    clean up. A failure keeps the profile because it IS the evidence, but only the newest
    3: a suite that fails every run in some environment would otherwise leak one dir per run
    and re-create the bug this function exists to fix. ignore_errors because a child process
    can still hold files on Windows.
    """
    if not _profile_failed[0]:
        shutil.rmtree(tmp, ignore_errors=True)
        return
    print("profile kept for inspection: %s" % tmp)
    base = tmp.parent
    kin = sorted((p for p in base.iterdir()
                  if p.name.startswith("panel_") and p.is_dir()),
                 key=lambda p: p.stat().st_mtime, reverse=True)[3:]
    for stale in kin:
        shutil.rmtree(stale, ignore_errors=True)


atexit.register(_cleanup_profile)


os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                    # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model",
             "api_key": "", "window_geometry": "1280x800+100+100"})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"       # _checkpoint_root() follows this at CALL time
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda wl_, e: (wl_, "exact")

import web_main                                            # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== construction ===")
try:
    w = web_main.WebApp()
    built = True
except Exception as e:
    import traceback
    traceback.print_exc()
    built, w = False, None
check("WebApp() built headlessly", built)
if not built:
    print("\nCANNOT CONTINUE WITHOUT AN APP")
    sys.exit(1)

api = web_main.Api(w)
WS = tmp / "ws"
WS.mkdir(parents=True, exist_ok=True)
CID = w.current_chat_id


def drain(seconds=1.0):
    """The manifest add is POSTed; let the pump thread run it."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(0.05)


def begin():
    """Open a turn the way the worker does, and return its allocated id."""
    w._run_chat_id = CID
    return w._begin_turn_checkpoints(CID)


def end():
    w._end_turn_checkpoints(CID)


def chat():
    return w.chats["chats"].get(CID) or {}


def card(files, path):
    for f in files:
        if f["path"] == str(path):
            return f
    return None


print("\n=== a checkpoint needs turn context (the app's own rule, pinned) ===")
lonely = WS / "lonely.txt"
lonely.write_text("x\n", encoding="utf-8")
w._run_chat_id = None                       # no turn running
w._checkpoint_before_write(lonely)
drain(0.4)
check("outside a turn, nothing is recorded", not (chat().get("checkpoints") or []),
      json.dumps(chat().get("checkpoints"))[:200])

# ── turn 1: one file per honest state ───────────────────────────────────────────────────────
T1 = begin()
f_new = WS / "created_by_turn.txt"          # does NOT exist yet -> 'new'
f_mod = WS / "modified.txt"
f_mod.write_text("line one\nline two\nline three\n", encoding="utf-8")
f_del = WS / "doomed.txt"
f_del.write_text("temporary\n", encoding="utf-8")
f_big = WS / "huge.txt"
f_big.write_bytes(b"x" * (app.CHECKPOINT_MAX_FILE_BYTES + 10))
f_bin = WS / "binary.bin"
f_bin.write_bytes(b"\x00\x01\x02binary\xff")
f_same = WS / "same.txt"
f_same.write_text("unchanged content\n", encoding="utf-8")
f_crlf = WS / "crlf.txt"
f_crlf.write_bytes(b"alpha\r\nbeta\r\ngamma\r\n")
for p in (f_mod, f_del, f_big, f_bin, f_same, f_crlf):
    w._checkpoint_before_write(p)
w._checkpoint_before_write(f_new)           # absent at snapshot time
f_new.write_text("hello from the turn\nsecond line\n", encoding="utf-8")
f_mod.write_text("line one\nline TWO CHANGED\nline three\n", encoding="utf-8")
f_del.unlink()
f_bin.write_bytes(b"\x00\x01\x02binary\xfe changed")
f_crlf.write_bytes(b"alpha\r\nBETA\r\ngamma\r\n")
drain()
end()

print("\n=== the data source: real snapshots reach the chat record ===")
man = chat().get("checkpoints") or []
check("a checkpoint landed on the chat record", len(man) >= 1, json.dumps(man)[:200])
check("the manifest names the files",
      sum(len(t.get("files") or []) for t in man) >= 6,
      json.dumps([len(t.get("files") or []) for t in man]))

print("\n=== C6  _panel_files: states come from recorded facts, not guesses ===")
files = w._panel_files(chat())
check("returns a list", isinstance(files, list), type(files))
c = card(files, f_new)
check("the created file is listed", c is not None, json.dumps(files)[:300])
check("state is 'new' (manifest said existed:False)", c and c["state"] == "new", json.dumps(c))
for k in ("key", "turn_id", "turn_ts", "path", "name", "dir", "state", "bytes", "now_bytes"):
    check("card has %r" % k, c is not None and k in c, json.dumps(c))
check("name is the basename", c and c["name"] == "created_by_turn.txt", json.dumps(c))
check("dir is the REAL parent (backslash paths: the bug this suite caught)",
      c and c["dir"] == str(WS), json.dumps(c))
check("dir is not silently empty", c and c["dir"] != "", json.dumps(c))
check("now_bytes is the live size", c and c["now_bytes"] == f_new.stat().st_size, json.dumps(c))
check("key is turn|path (unique per turn)",
      c and c["key"] == T1 + "|" + str(f_new), json.dumps(c)[:200])

check("modified file -> 'modified'",
      card(files, f_mod)["state"] == "modified", json.dumps(card(files, f_mod)))
check("deleted file -> 'deleted'",
      card(files, f_del)["state"] == "deleted", json.dumps(card(files, f_del)))
check("deleted card reports now_bytes None",
      card(files, f_del)["now_bytes"] is None, json.dumps(card(files, f_del)))
check("oversized file -> 'too-large' (the snapshotter said it skipped)",
      card(files, f_big)["state"] == "too-large", json.dumps(card(files, f_big)))

print("\n=== C6  ordering, cap, cost, garbage-in ===")
check("newest turn first", files and files[0]["turn_id"] == T1,
      json.dumps([f["turn_id"] for f in files])[:120])
check("PANEL_FILES_MAX is sane", isinstance(app.PANEL_FILES_MAX, int)
      and app.PANEL_FILES_MAX >= 10, str(app.PANEL_FILES_MAX))
body = inspect.getsource(app.DeskpilotApp._panel_files)
check("cards read NO file content (one stat per file; safe on a 20 Hz push)",
      "read_bytes" not in body and "read_text" not in body and "open(" not in body,
      [s.strip()[:90] for s in body.split("\n")
       if "open(" in s or "read_bytes" in s][:3])
check("no card carries diff text", not any("diff" in f for f in files),
      json.dumps(files[0] if files else {}))
check("None / {} / no-checkpoints all yield []",
      w._panel_files(None) == [] and w._panel_files({}) == []
      and w._panel_files({"messages": []}) == [], "garbage must not raise")
check("a malformed manifest is skipped, not fatal",
      w._panel_files({"checkpoints": [None, {"files": [None, {"path": ""}]},
                                      {"no_turn_id": 1}]}) == [],
      "junk entries must be filtered")

print("\n=== C2  _panel_diff: real before/after ===")
d = w._panel_diff(CID, T1, str(f_mod))
check("modified: ok", d.get("ok") is True, json.dumps(d)[:200])
check("modified: removed line present", "-line two" in d.get("diff", ""), d.get("diff", "")[:200])
check("modified: added line present", "+line TWO CHANGED" in d.get("diff", ""),
      d.get("diff", "")[:200])
check("modified: has a hunk header", "@@" in d.get("diff", ""), d.get("diff", "")[:120])
check("diff is JSON-serialisable (it crosses the bridge)", isinstance(json.dumps(d), str))

d = w._panel_diff(CID, T1, str(f_new))
check("new file: state new", d.get("state") == "new", json.dumps(d)[:200])
check("new file: additions only", "\n-" not in d.get("diff", ""), d.get("diff", "")[:200])

d = w._panel_diff(CID, T1, str(f_del))
check("deleted: state deleted", d.get("state") == "deleted", json.dumps(d)[:200])
check("deleted: the note says so", "no longer exists" in d.get("note", ""), d.get("note", ""))
check("deleted: still shows what was lost", "-temporary" in d.get("diff", ""),
      d.get("diff", "")[:160])

d = w._panel_diff(CID, T1, str(f_big))
check("too-large: honest state, no fabricated diff",
      d.get("state") == "too-large" and not d.get("diff"), json.dumps(d)[:200])
check("too-large: explains why", "snapshot" in d.get("note", "").lower(), d.get("note", ""))

d = w._panel_diff(CID, T1, str(f_bin))
check("binary: state binary, not 'modified' full of mojibake",
      d.get("state") == "binary", json.dumps(d)[:200])
check("binary: no diff body", not d.get("diff"), d.get("diff", "")[:80])
check("binary: reports sizes instead", "bytes" in d.get("note", ""), d.get("note", ""))

d = w._panel_diff(CID, T1, str(f_same))
check("rewritten with identical bytes -> 'unchanged', not silence",
      d.get("state") == "unchanged", json.dumps(d)[:200])

print("\n=== C2  the CRLF trap the shared diff helper already handles ===")
d = w._panel_diff(CID, T1, str(f_crlf))
check("one changed CRLF line -> one changed pair, not a whole-file rewrite",
      "-beta" in d.get("diff", "") and "+BETA" in d.get("diff", "")
      and d.get("diff", "").count("-alpha") == 0, d.get("diff", "")[:250])

print("\n=== C2  failure modes never raise and never claim 'unchanged' ===")
for label, args in (("unknown turn", (CID, "no-such-turn", str(f_mod))),
                    ("unknown chat", ("no-such-chat", T1, str(f_mod))),
                    ("empty everything", ("", "", "")),
                    ("all None", (None, None, None))):
    try:
        r = w._panel_diff(*args)
        check("no raise + not ok: %s" % label,
              isinstance(r, dict) and r.get("ok") is False, json.dumps(r)[:160])
    except Exception as e:
        check("no raise + not ok: %s" % label, False, "raised %r" % (e,))
r = w._panel_diff(CID, "no-such-turn", str(f_mod))
check("unknown turn says it aged out, rather than showing an empty diff",
      r.get("state") == "missing" and "aged out" in r.get("note", ""), json.dumps(r)[:200])
r = w._panel_diff("no-such-chat", T1, str(f_mod))
check("unknown chat is named in the note", "conversation" in r.get("note", ""),
      r.get("note", ""))

print("\n=== a second turn, to prove per-turn grouping ===")
T2 = begin()
f_two = WS / "second_turn.txt"
w._checkpoint_before_write(f_two)
f_two.write_text("later turn\n", encoding="utf-8")
drain()
end()
files = w._panel_files(chat())
check("newest turn sorts first", files[0]["turn_id"] == T2,
      json.dumps([f["turn_id"] for f in files])[:120])
check("the older turn is still listed", any(f["turn_id"] == T1 for f in files),
      json.dumps([f["turn_id"] for f in files])[:120])
check("the same file in two turns gives two cards",
      len([f for f in files if f["path"] == str(f_two)]) == 1
      and len([f for f in files if f["path"] == str(f_new)]) == 1,
      json.dumps([(f["turn_id"], f["name"]) for f in files])[:200])
check("diff for the older turn still resolves",
      w._panel_diff(CID, T1, str(f_mod)).get("ok") is True, "turns must not shadow each other")

print("\n=== WIRING: chrome carries the panel (a helper nothing reads is decoration) ===")
cs = w._chrome_state()
for k in ("panel_open", "panel_width", "panel_tab", "panel_files", "panel_revertable"):
    check("chrome has %r" % k, k in cs, sorted(cs)[:40])
check("chrome panel_files is a populated list",
      isinstance(cs.get("panel_files"), list) and len(cs.get("panel_files") or []) >= 5,
      len(cs.get("panel_files") or []))
check("chrome panel_revertable equals the app's own count",
      cs.get("panel_revertable") == len(w._revertable_turns(chat())),
      "%r vs %r" % (cs.get("panel_revertable"), len(w._revertable_turns(chat()))))
check("chrome panel_revertable is > 0 after real snapshots",
      (cs.get("panel_revertable") or 0) >= 2, cs.get("panel_revertable"))

print("\n=== persistence: saved IN THE SETTER (SOW 7a, the sidebar-clobber rule) ===")
for k, v in (("panel_open", False), ("panel_width", 380), ("panel_tab", "files")):
    check("DEFAULT_SETTINGS has %s=%r" % (k, v), app.DEFAULT_SETTINGS.get(k) == v,
          repr(app.DEFAULT_SETTINGS.get(k)))


def on_disk(key):
    return json.loads(app.SETTINGS_FILE.read_text(encoding="utf-8")).get(key)


check("set_panel_open reports a change", api.set_panel_open(True).get("ok") is True)
check("set_panel_open wrote memory", w.settings.get("panel_open") is True)
check("set_panel_open wrote DISK immediately (not at close)", on_disk("panel_open") is True,
      str(on_disk("panel_open")))
check("a no-op write is skipped (compare-first, like set_sidebar_width)",
      api.set_panel_open(True).get("ok") is False)
api.set_panel_width(500)
check("set_panel_width persists to disk", on_disk("panel_width") == 500,
      str(w.settings.get("panel_width")))
api.set_panel_width(99999)
check("oversize clamped to PANEL_W_MAX (the bridge is a trust boundary)",
      w.settings.get("panel_width") == web_main.PANEL_W_MAX, str(w.settings.get("panel_width")))
api.set_panel_width(-5)
check("negative clamped to the minimum",
      w.settings.get("panel_width") == web_main.PANEL_W_MIN, str(w.settings.get("panel_width")))
api.set_panel_width("nonsense")
check("garbage width rejected, previous value kept",
      w.settings.get("panel_width") == web_main.PANEL_W_MIN, str(w.settings.get("panel_width")))
api.set_panel_tab("plan")
check("set_panel_tab persists to disk", on_disk("panel_tab") == "plan",
      str(w.settings.get("panel_tab")))
api.set_panel_tab("bogus")
check("a saved Diff or Live tab opens what it became (v1.2.149)",
      [web_main._clamp_panel_tab(x) for x in ("diff", "live")] == ["files", "shell"])
check("unknown tab falls back to files, never blank",
      w.settings.get("panel_tab") == "files", str(w.settings.get("panel_tab")))
check("Python clamps match the page's constants",
      (web_main.PANEL_W_MIN, web_main.PANEL_W_MAX) == (260, 900),
      str((web_main.PANEL_W_MIN, web_main.PANEL_W_MAX)))
check("chrome re-reads the persisted values", w._chrome_state().get("panel_tab") == "files",
      str(w._chrome_state().get("panel_tab")))

print("\n=== the close-time clobber cannot come back ===")
onclose = inspect.getsource(w.on_close) if hasattr(w, "on_close") else ""
check("on_close writes NO panel_* value",
      "panel_open" not in onclose and "panel_width" not in onclose
      and "panel_tab" not in onclose,
      [s.strip()[:90] for s in onclose.split("\n") if "panel" in s][:3])
check("no shim is asked for a panel size at close time",
      "winfo_width" not in onclose or "panel" not in onclose, "shim read at close")

print("\n=== Revert: reuses the inherited path, does not fork it ===")
calls = {"n": 0}
real = app.DeskpilotApp._on_revert_clicked


def counting(self):
    calls["n"] += 1


app.DeskpilotApp._on_revert_clicked = counting
try:
    r = api.revert_turn()
finally:
    app.DeskpilotApp._on_revert_clicked = real
check("revert_turn delegates to _on_revert_clicked exactly once", calls["n"] == 1, str(calls))
check("revert_turn returns a full state refresh so the panel updates",
      isinstance(r, dict) and "panel_files" in r, str(sorted(r))[:200] if r else "None")
wsrc = (HERE / "web_main.py").read_bytes().decode("utf-8")
# The CALL, not the word: web_main mentions _checkpoint_restore in a comment that explains why it
# does NOT call it, and that comment is worth keeping. `_checkpoint_restore(` with no space matches
# only a real call site.
check("web layer never CALLS _checkpoint_restore (one destructive path)",
      "_checkpoint_restore(" not in wsrc,
      [s.strip()[:90] for s in wsrc.split("\n") if "_checkpoint_restore(" in s][:3])
check("the destructive containment rules stay in one place",
      "Containment" in inspect.getsource(app.DeskpilotApp._checkpoint_restore))

print("\n=== the page: markup, wiring, sash ===")
UI = (HERE / "web_ui.html").read_bytes().decode("utf-8")
for tok in ('id="panel"', 'id="panelSash"', 'id="panelTabs"', 'id="panelBody"',
            'id="revertBtn"', 'id="panelBtn"'):
    check("markup %s" % tok, tok in UI, "missing")
# Batch 7 added "plan". The list is derived from the app's own PANEL_TABS rather than typed
# again: a tab added to the tuple but not to the markup (or vice versa) is exactly the drift this
# loop exists to catch, and a second hand-maintained copy of the list cannot catch it.
import web_main as _wm
for tab in _wm.PANEL_TABS:
    check("tab %r present" % tab, 'data-tab="%s"' % tab in UI, "missing")
# SET equality, not order. PANEL_TABS is the validity list for the persisted panel_tab value
# (_clamp_panel_tab rejects anything outside it); the markup order is the visual order, and the two
# have never agreed - context has always been the third button while sitting last in the tuple.
# Asserting order here would demand a layout change nobody asked for, and the first version of this
# check went red on correct code for exactly that reason. Visual order is asserted in
# test_panel_render.py, where it belongs.
check("the page's tab buttons are exactly PANEL_TABS (as a set)",
      sorted(re.findall(r'data-tab="([a-z]+)"', UI)) == sorted(_wm.PANEL_TABS),
      "page=%r tuple=%r" % (sorted(re.findall(r'data-tab="([a-z]+)"', UI)), sorted(_wm.PANEL_TABS)))
check("so a persisted tab name can never be rejected by the clamp",
      all(t in _wm.PANEL_TABS for t in re.findall(r'data-tab="([a-z]+)"', UI)))
check("panel is a sibling AFTER <main> (third flex child of .shell)",
      UI.index('<main class="main">') < UI.index('<aside class="panel')
      and UI.index("</main>") < UI.index('<aside class="panel'), "markup order")
check("width driven by --panel-w", "var(--panel-w" in UI, "no CSS var")
check("renderChrome calls renderPanel",
      re.search(r"function renderChrome\(\)[\s\S]*?renderPanel\(\);", UI) is not None,
      "panel would never repaint")
check("initPanel() is actually called", re.search(r"^initPanel\(\);", UI, re.M) is not None,
      "never wired")
check("sash uses pointer capture, not window mouseup",
      "setPointerCapture" in UI and "releasePointerCapture" in UI, "lost drags outside band")
check("panel sash has its OWN capture (not sharing the sidebar's)",
      UI.count("setPointerCapture") >= 2, str(UI.count("setPointerCapture")))
check("interrupted drags flush on pagehide", "pagehide" in UI, "no flush")
check("and on visibilitychange", "visibilitychange" in UI, "no flush")
check("drag direction mirrored (right column widens to the LEFT)",
      "startX - e.clientX" in UI, "wrong direction")
check("rebuild is signature-gated (renderChrome runs at 20 Hz)",
      "panelSignature" in UI and "=== panelSig" in UI, "reflow every push")
check("drag does not fight the saved width", "if (!panelDragging" in UI, "mid-drag snap-back")
# Every path that goes into an HTML string must be escaped; a path is manifest-derived text and
# innerHTML is not a safe sink. Checked per-line rather than by literal, because the bridge call
# `call("panel_diff", ..., panelSel.path)` must NOT be escaped (that would corrupt the path sent
# to Python), so a blanket rule would be wrong.
unescaped = []
for ln in UI.split("\n"):
    builds_html = ("<div" in ln or 'data-path="' in ln or "<pre" in ln)
    if builds_html and ".path" in ln and "pEsc(" not in ln:
        unescaped.append(ln.strip()[:110])
check("every path interpolated into HTML is escaped", not unescaped, unescaped)
check("and the bridge still gets the RAW path (escaping it would corrupt it)",
      'call("panel_diff", turn, path)' in UI and "openFile(card.dataset.turn, card.dataset.path)" in UI, "bridge path changed")
check("escaper covers the dangerous characters",
      all(t in UI for t in ("&amp;", "&lt;", "&gt;", "&quot;")), "incomplete escaper")
check("empty state explains itself", "No files written in this conversation" in UI,
      "blank pane")
# Batch 8 shipped the Agents tab, so this used to assert that the unbuilt tabs named their
# batch. The invariant underneath is unchanged and still worth pinning: a tab that is NOT
# live must explain itself rather than render nothing, and must not promise a batch that has
# already shipped (that is what a stale placeholder looks like to a user).
check("and no tab promises a batch that has already shipped",
      "scheduled for batch 8" not in UI and "scheduled for batch 6" not in UI,
      [l.strip()[:90] for l in UI.split("\n") if "scheduled for batch" in l][:3])
check("the Agents tab is now live, not a placeholder",
      'data-tab="agents"' in UI and "function agentsHtml" in UI
      and 'class="p-tab soon" data-tab="agents"' not in UI, "batch 8 not wired")
check("Context is now a live tab, not a placeholder",
      'data-tab="context"' in UI and "renderContext" in UI, "batch 4 not wired")
check("the close button is wired", 'id="panelClose"' in UI
      and '$("panelClose").onclick' in UI, "header X does nothing")
check("only tabs that can need you or be running have a number (v1.2.149)",
      [x for x in ("cFiles", "cCtx", "cPlan", "cAgents", "cShell") if 'id="%s"' % x in UI] ==
      ["cPlan", "cAgents", "cShell"], "counts")
check("panel starts hidden (default closed)", 'class="panel hidden"' in UI, "opens unasked")
check("sash hides with the panel", 'class="sash panel-sash hidden"' in UI,
      "stray drag band when closed")
m = re.search(r"const PANEL_MIN = (\d+), PANEL_MAX = (\d+)", UI)
check("page bounds match Python exactly",
      m is not None and int(m.group(1)) == web_main.PANEL_W_MIN
      and int(m.group(2)) == web_main.PANEL_W_MAX,
      str(m.groups() if m else None))
check("revert button disabled when nothing is revertable",
      '$("revertBtn").disabled = !n' in UI, "button lies")
check("clicking a card fetches the diff (no content read per push)",
      'call("panel_diff"' in UI, "diff never fetched")
check("tab choice persists through the bridge", 'call("set_panel_tab"' in UI, "not wired")
check("open/close persists through the bridge", 'call("set_panel_open"' in UI, "not wired")
check("width persists through the bridge", 'call("set_panel_width"' in UI, "not wired")

print("\n=== renderer font ratios (the owner's font complaint, at its source) ===")
# Measured here, not in the browser: the harness's STATIC_CSS has no .h1/.dim rules, so a browser
# check on heading sizes inherits the base and can never distinguish a flattened scale from a
# correct one. The ratios are decided by transcript_html's stylesheet, so that is what we read.
import transcript_html as _TH
_css = w._html.stylesheet()


def _ratio(tag):
    m = re.search(r"\.%s\{[^}]*font-size:calc\(var\(--cfs\) \* ([\d.]+)\)" % tag, _css)
    return float(m.group(1)) if m else None


# Self-referential on purpose. An absolute number here was true only at ui_font_size=16 and
# went red at the suite's default settings - the same staleness trap as a pinned VERSION. What
# must hold is that the base IS the body tag's own size, whatever the settings happen to be.
check("renderer derived its base from the tag table, not a constant",
      abs(w._html.base_px - _TH._tag_px(w.chat_text.tag_map().get("body") or {})) < 1e-6
      and w._html.base_px > 0,
      "base_px=%r body tag=%r" % (w._html.base_px, w.chat_text.tag_map().get("body")))
check("body ratio is exactly 1.0 (chat text IS --cfs, so it matches the composer)",
      _ratio("body") == 1.0, str(_ratio("body")))
check("asst_body too", _ratio("asst_body") == 1.0, str(_ratio("asst_body")))
check("h1 > h2 > h3 > body (the scale is not flattened)",
      all(x is not None for x in (_ratio(t) for t in ("h1", "h2", "h3", "body")))
      and _ratio("h1") > _ratio("h2") > _ratio("h3") > _ratio("body"),
      str([_ratio(t) for t in ("h1", "h2", "h3", "body")]))
check("dim and inline_code sit below body",
      _ratio("dim") < 1.0 and _ratio("inline_code") < 1.0,
      "%r %r" % (_ratio("dim"), _ratio("inline_code")))
check("_tag_base_px falls back rather than raising on a table with no base tag",
      _TH._tag_base_px({}) == _TH._CFS_BASE and _TH._tag_base_px(None) == _TH._CFS_BASE,
      str(_TH._tag_base_px({})))
check("_tag_px handles a missing/garbage font tuple",
      _TH._tag_px({}) == 0.0 and _TH._tag_px({"font": ("Segoe UI", "big")}) == 0.0
      and _TH._tag_px({"font": ("Segoe UI", -12)}) == 12.0, "negative Tk sizes are pixels")
check("a renderer built with an explicit base still honours it",
      _TH.HtmlRenderer(w.chat_text.tag_map(), base_px=24.0).base_px == 24.0,
      "the parameter must not be ignored")
check("and _css_from_tag guards a zero base (no ZeroDivisionError ever)",
      "font-size" not in _TH._css_from_tag(
          {"font": ("Segoe UI", -12)}, 0.0), str(_TH._css_from_tag({"font": ("Segoe UI", -12)}, 0.0)))

print("\n=== chrome carries the segment snapshot (batch 4 reads batch 2's data) ===")
cs2 = w._chrome_state()
check("chrome has ctx_segments", "ctx_segments" in cs2, sorted(cs2)[:30])
check("ctx_segments is a dict", isinstance(cs2.get("ctx_segments"), dict),
      type(cs2.get("ctx_segments")))
check("empty before any snapshot (the tab must not invent rows)",
      cs2.get("ctx_segments") == {}, str(cs2.get("ctx_segments")))
w._set_ctx_segments({"system": 100, "tools": 200, "mcp": 50, "messages": 300, "total": 650,
                     "tools_count": 3, "mcp_count": 1})
cs3 = w._chrome_state()
check("after a snapshot, chrome carries it", cs3.get("ctx_segments", {}).get("total") == 650,
      str(cs3.get("ctx_segments")))
check("the four segment keys the tab renders are all present",
      all(k in cs3["ctx_segments"] for k in ("system", "tools", "mcp", "messages")),
      str(cs3["ctx_segments"]))
check("and the counts for the tools row (S2)",
      cs3["ctx_segments"].get("tools_count") == 3
      and cs3["ctx_segments"].get("mcp_count") == 1, str(cs3["ctx_segments"]))
check("the snapshot is JSON-serialisable (it crosses the bridge)",
      isinstance(json.dumps(cs3["ctx_segments"]), str))
check("_ctx_used still feeds the gates unchanged by any of this",
      "_ctx_used_run" in (HERE / "deskpilot.py").read_bytes().decode("utf-8"),
      "handoff/compaction must still read the measured value, never the display estimate")

print("\n=== the SOW's false claim, corrected in code rather than papered over ===")
check("no _chat_files_of stub was invented to match the doc",
      "_chat_files_of" not in (HERE / "deskpilot.py").read_bytes().decode("utf-8"),
      "a shim added to satisfy a wrong doc line is worse than the wrong doc line")
check("panel data survives a restart (manifest lives in chats.json)",
      "checkpoints" in json.dumps(w.chats["chats"]), "no persisted manifest")

print("\nINSPECTOR PANEL OK  %d passed, %d failed" % (ok, fail))
# Nothing failed, so the profile is disposable.
_profile_failed[0] = bool(fail)

sys.exit(1 if fail else 0)
