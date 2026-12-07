# -*- coding: utf-8 -*-
r"""Batch 10 (A4): background shells - a live process registry the model and the user can reach.

WHAT THIS IS. `run_background` starts a detached command and returns an id immediately; `processes`
lists / reads / kills them; the Shell tab shows the live ones above C14's historical log. The
distinction that shapes the design: C14's log is rebuilt from stored messages and survives a
restart, this is a registry of OS processes that does not.

WHY IT IS WRITTEN THIS WAY. SOW §5a exists because batch 0's visual proofs were manual-only, which
is how the sidebar-clobber bug passed the gate. So every behavioural claim here runs the REAL code
path: real subprocesses are spawned and reaped, the real tool handlers are called, the real
`_bg_tick` is invoked. Nothing asserts about a stub of a stub.

FOUR CHECKS IN THE FIRST DRAFT WERE WRONG AND READING THE SOURCE CAUGHT THEM:
  * `_bg_kill` on an already-finished job returns `ok: True, killed: False` (it is an answer, not a
    failure). The draft asserted `ok is False` - it would have gone red on correct code.
  * The panel path filters on `current_chat_id`; the TOOL path filters on `_run_chat_id`. They are
    different attributes, so a check that set only one measured the wrong thing.
  * `_chrome_dirty` cannot be asserted through `_post` on a live WebApp: the pump runs headlessly
    and `_push_view` returns early when `_win is None`, so the flag is set and never cleared. The
    tick checks therefore run on a bare instance with no pump thread, where the flag is the tick's
    own doing and nothing else can touch it.
  * `_bg_rows("")` used to mean "no filter" and returned EVERY conversation's jobs. That was a real
    leak (fixed in patch H) and the draft asserted the fixed behaviour, so it would have failed
    until the fix landed - which is the correct order, and is why it is kept.
"""
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time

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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b10_"))
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                        # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                               # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== construction ===")
try:
    w = web_main.WebApp()
    built = True
except Exception:
    import traceback
    traceback.print_exc()
    built, w = False, None
check("WebApp() built headlessly", built)
if not built:
    print("\nCANNOT CONTINUE WITHOUT AN APP")
    sys.exit(1)
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA

CID = "b10chat"
w.chats = {"chats": {CID: {"id": CID, "title": "B10", "messages": [], "created": 1}},
           "order": [CID]}
# The panel filters on current_chat_id, the tool on _run_chat_id. Both, or a check measures the
# wrong path.
w.current_chat_id = CID
w._run_chat_id = CID


def wait_exit(job, secs=8.0):
    """Poll until the child is really gone. A timing value never decides a result."""
    t0 = time.time()
    while time.time() - t0 < secs:
        job.poll()
        if job.finished is not None:
            return True
        time.sleep(0.05)
    return False


def wait_flag(secs=3.0):
    """Wait for a queued _post to reach the pump. Returns whether it landed."""
    t0 = time.time()
    while time.time() - t0 < secs:
        if w._chrome_dirty:
            return True
        time.sleep(0.02)
    return False


# ── 1. the registry ──────────────────────────────────────────────────────────
print("\n=== the registry ===")
check("_bg_registry() returns a dict", isinstance(w._bg_registry(), dict))
check("the lock exists after the call", getattr(w, "_bg_lock", None) is not None)
check("the registry attribute is the one _bg_tick reads", hasattr(w, "_bg_jobs"),
      [a for a in dir(w) if a.startswith("_bg_")])
check("nothing is registered yet", w._bg_registry() == {}, w._bg_registry())

# ── 2. a real detached command starts, runs, and is registered ────────────────
print("\n=== spawning a real command ===")
r = w._tool_run_background(command="ping -n 12 127.0.0.1 > nul")
check("run_background answers, not raises", isinstance(r, str), type(r))
check("it reports an id", "Started background command bg1 (pid" in r, r[:200])
check("it says the turn continues now", "this turn continues now" in r, r[:300])
check("it says Stop will not kill it", "Stop will not kill it" in r, r[:300])
check("it says the app closing DOES kill it", "does NOT survive the app closing" in r, r[:300])
check("it says you will not be told when it finishes",
      "you will not be told when it finishes" in r, r[:300])
check("it echoes the command", "ping" in r, r[-200:])
check("the job is in the registry", "bg1" in w._bg_registry(), list(w._bg_registry()))
job = w._bg_get("bg1")
check("_bg_get returns the job", job is not None)
check("the process is really alive", job is not None and job.alive())
check("it recorded which conversation owns it", job.chat_id == CID, job.chat_id)
check("spawn marked chrome dirty (through the real _post + pump)", wait_flag())

# ── 3. the row shape the panel and the tool both read ────────────────────────
print("\n=== the row shape (the JS reads exactly these names) ===")
rows = w._bg_rows(CID)
check("_bg_rows returns one row", len(rows) == 1, rows)
row = rows[0] if rows else {}
WANT = {"id", "command", "running", "rc", "killed", "dur",
        "out_chars", "err_chars", "dropped", "preview"}
check("the row carries exactly the fields the panel reads", set(row) == WANT,
      sorted(set(row) ^ WANT))
check("running is a bool, not a word", row.get("running") is True, row.get("running"))
check("there is NO state word on the row (the JS derives it)", "state" not in row, sorted(row))
check("the command is echoed", "ping" in str(row.get("command")), row.get("command"))
check("dur is a number while it runs", isinstance(row.get("dur"), (int, float)), row.get("dur"))

# ── 4. conversation containment ──────────────────────────────────────────────
print("\n=== one conversation cannot see, read or stop another's processes ===")
check("rows for a different chat are empty", w._bg_rows("other-chat") == [], w._bg_rows("other"))
check("rows with NO chat id are empty, not every conversation's",
      w._bg_rows("") == [], w._bg_rows(""))
w._run_chat_id = "other-chat"
lst = w._tool_processes(action="list")
check("the tool lists nothing for another conversation",
      "No background commands in this conversation" in lst, lst[:200])
out = w._tool_processes(action="output", id="bg1")
check("the tool refuses to READ across conversations",
      out.startswith("ERROR:") and "different conversation" in out, out[:200])
kill = w._tool_processes(action="kill", id="bg1")
check("the tool refuses to KILL across conversations",
      kill.startswith("ERROR:") and "different conversation" in kill, kill[:200])
check("and the job really is still running after that refusal", job.alive())
w._run_chat_id = CID

# ── 5. the list action, on a live job ────────────────────────────────────────
print("\n=== the list action ===")
lst = w._tool_processes(action="list")
check("it names the id", "bg1" in lst, lst[:200])
check("it says running", "[running]" in lst, lst[:200])
check("it shows the command", "ping" in lst, lst[:200])
# Only when there IS output: ping writes nothing, so the byte line is legitimately absent here.
# Asserting it unconditionally was my error, not the app's - the wording is proven below, on bg2.
check("a job with no output says so instead of claiming 0 B", "(no output yet)" in lst, lst[:300])
check("it explains how to get more", "action=output" in lst and "action=kill" in lst, lst[-200:])
check("an unknown action is refused, not guessed",
      w._tool_processes(action="attach", id="bg1").startswith("ERROR:"))
missing = w._tool_processes(action="output", id="bg999")
check("an unknown id explains that nothing survives a restart",
      missing.startswith("ERROR:") and "restarted" in missing, missing[:220])

# ── 6. a command that finishes ───────────────────────────────────────────────
print("\n=== a command that finishes ===")
r2 = w._tool_run_background(command="echo b10-marker")
check("a second command starts", "Started background command bg2 (pid" in r2, r2[:160])
job2 = w._bg_get("bg2")
check("it exits on its own", job2 is not None and wait_exit(job2))
check("the exit code is 0", job2.rc == 0, job2.rc)
check("its output was captured", "b10-marker" in job2.text("out"), job2.text("out")[:120])
r2row = [x for x in w._bg_rows(CID) if x["id"] == "bg2"]
check("the row exists", len(r2row) == 1, w._bg_rows(CID))
r2row = r2row[0] if r2row else {}
check("the row now reports not-running", r2row.get("running") is False, r2row)
check("the row carries the exit code", r2row.get("rc") == 0, r2row)
check("the preview holds the output", "b10-marker" in str(r2row.get("preview")), r2row)
check("dur is measured for a finished job", isinstance(r2row.get("dur"), (int, float)), r2row)
lst = w._tool_processes(action="list")
check("the tool reports the finished one as exit 0", "exit 0" in lst, lst[:300])
check("and the live one as running", "[running]" in lst, lst[:300])
# bg2 wrote something, so THIS is where the byte count belongs (bg1's ping wrote nothing).
check("a job with output reports its byte counts", "out " in lst and " err " in lst, lst[:400])
check("newest first", lst.index("bg2") < lst.index("bg1"), lst[:300])

# ── 7. the tick, on a bare instance so nothing else can move the flag ────────
print("\n=== _bg_tick: noticing a finish, once ===")
# A live WebApp cannot prove this: its pump drains _post continuously and _push_view returns early
# headlessly, so _chrome_dirty is set and never cleared. A bare instance has no pump thread, so the
# flag can only be the tick's own doing. _post is stubbed to a no-op because _bg_spawn calls it.
b = app.DeskpilotApp.__new__(app.DeskpilotApp)
b._post = lambda fn: None
b._run_chat_id = "tickchat"
b._chrome_dirty = False
b._bg_registry()
sp = b._bg_spawn("echo tick-me", [sys.executable, "-c", "print('tick-me')"], None, str(tmp))
check("the bare instance can spawn a real job", sp.get("ok") is True, sp)
tjob = b._bg_get(sp.get("id", ""))
check("it is running", tjob is not None and tjob.alive())
check("the tick registers a running job as pending", (b._bg_tick() is None
      and sp["id"] in getattr(b, "_bg_seen", set()), getattr(b, "_bg_seen", None))[0]
      if tjob else False, getattr(b, "_bg_seen", None))
check("a still-running job does not repaint", b._chrome_dirty is False, b._chrome_dirty)
check("the job finishes", wait_exit(tjob))
b._bg_tick()
check("the tick notices the finish and marks chrome dirty", b._chrome_dirty is True)
b._chrome_dirty = False
b._bg_tick()
check("and only ONCE - a settled job must not repaint at 20 Hz",
      b._chrome_dirty is False, b._chrome_dirty)
check("the pending set is emptied once nothing is outstanding", b._bg_seen == set(), b._bg_seen)
b._chrome_dirty = False
b._bg_tick()
check("a registry of only finished jobs costs no repaint", b._chrome_dirty is False)
b._bg_jobs = {}
b._chrome_dirty = False
b._bg_tick()
check("an empty registry: the tick neither raises nor repaints", b._chrome_dirty is False)
b._bg_jobs = None
b._chrome_dirty = False
b._bg_tick()
check("a half-built instance (no registry yet) does not raise", b._chrome_dirty is False)
b._bg_reap_all("tickchat")

# ── 8. the panel's on-click read ─────────────────────────────────────────────
print("\n=== the panel's on-click read (current_chat_id path) ===")
d = w._panel_bg_output("bg2")
check("it answers a dict", isinstance(d, dict), type(d))
check("ok", d.get("ok") is True, d)
check("the output is there", "b10-marker" in str(d.get("output")), d)
check("a clean exit is reported as ok, not running", d.get("state") == "ok", d.get("state"))
check("the command is echoed", "echo" in str(d.get("command")), d.get("command"))
w.current_chat_id = "elsewhere"
d2 = w._panel_bg_output("bg2")
check("a foreign id is refused, not read", d2.get("ok") is False, d2)
check("and says why", "different conversation" in str(d2.get("note")), d2)
w.current_chat_id = CID
d3 = w._panel_bg_output("bg999")
check("a vanished id says so instead of showing stale text",
      d3.get("ok") is False and "not running in this app session" in str(d3.get("note")), d3)

# ── 9. kill ──────────────────────────────────────────────────────────────────
print("\n=== stopping a live command ===")
k = w._bg_kill("bg1")
check("kill reports it killed something", k.get("ok") is True and k.get("killed") is True, k)
check("the process is gone", not job.alive())
check("it is marked killed, not crashed", job.killed is True and job.rc is not None,
      (job.killed, job.rc))
k2 = w._bg_kill("bg1")
check("killing a finished job is an ANSWER, not a failure (ok True, killed False)",
      k2.get("ok") is True and k2.get("killed") is False, k2)
check("and it says it had already finished", "already finished" in str(k2.get("note")), k2)
k3 = w._bg_kill("bg999")
check("killing an unknown id is an answer, not an exception", k3.get("ok") is False, k3)
check("the tool reports the killed one", "killed" in w._tool_processes(action="list"),
      w._tool_processes(action="list")[:300])
kt = w._tool_processes(action="kill", id="bg2")
check("the tool's kill of a finished job explains itself", "already finished" in kt, kt[:200])

# ── 10. the caps ─────────────────────────────────────────────────────────────
print("\n=== the caps ===")
MAXK, TOTK = app.BG_MAX_JOBS, app.BG_MAX_JOBS_TOTAL
check("a per-conversation cap exists", isinstance(MAXK, int) and MAXK >= 1, MAXK)
check("an app-wide cap exists and is not lower", isinstance(TOTK, int) and TOTK >= MAXK,
      (MAXK, TOTK))
app.BG_MAX_JOBS = 1
try:
    w._tool_run_background(command="ping -n 9 127.0.0.1 > nul")
    blocked = w._tool_run_background(command="echo refused")
    check("a second LIVE command in one conversation is refused",
          blocked.startswith("ERROR:") and "already has" in blocked, blocked[:220])
    check("the refusal names the way out", "kill one with the processes tool" in blocked,
          blocked[:220])
    check("nothing was registered for the refused command",
          "bg4" not in w._bg_registry(), sorted(w._bg_registry()))
finally:
    app.BG_MAX_JOBS = MAXK
    w._bg_reap_all(CID)

# ── 11. a timeout is refused BEFORE the process starts ───────────────────────
print("\n=== the timeout refusal ===")
before = set(w._bg_registry())
t = w._tool_run_background(command="echo no-timeout-here", timeout=30)
check("a background timeout is refused", t.startswith("ERROR:"), t[:160])
check("it explains that nothing would enforce it", "nothing is waiting on it" in t, t[:300])
check("it points at the foreground tool", "run it in the foreground" in t, t[:300])
check("NOTHING WAS SPAWNED - the first draft started the process then killed it",
      set(w._bg_registry()) == before, sorted(set(w._bg_registry()) ^ before))
check("a zero timeout is not treated as one",
      w._tool_run_background(command="echo zero-ok", timeout=0).startswith("Started"))
check("a blank timeout is not treated as one",
      w._tool_run_background(command="echo blank-ok", timeout="").startswith("Started"))
w._bg_reap_all(CID)

# ── 12. bad input ────────────────────────────────────────────────────────────
print("\n=== bad input ===")
check("an empty command is refused", w._tool_run_background(command="").startswith("ERROR:"))
check("whitespace is refused", w._tool_run_background(command="   ").startswith("ERROR:"))
check("None is refused, not stringified into the command 'None'",
      w._tool_run_background(command=None).startswith("ERROR:"))
check("a non-dict tail is tolerated", "bg999" in w._tool_processes(action="output", id="bg999",
                                                                  tail="lots"))

# ── 13. reaping ──────────────────────────────────────────────────────────────
print("\n=== reaping ===")
w._tool_run_background(command="ping -n 20 127.0.0.1 > nul")
alive_before = [j for j in w._bg_registry().values() if j.alive()]
check("there is a live job to reap", len(alive_before) >= 1, len(alive_before))
n = w._bg_reap_all(CID)
check("reaping this conversation returns a count", n >= 1, n)
check("the registry is empty for it", w._bg_rows(CID) == [], w._bg_rows(CID))
check("every job's process is really gone",
      all(not j.alive() for j in w._bg_registry().values()),
      [(kk, vv.alive()) for kk, vv in w._bg_registry().items()])
check("reaping again is 0, not an error", w._bg_reap_all(CID) == 0)
check("reaping a chat with nothing is 0", w._bg_reap_all("nope") == 0)
check("reaping nothing at all is 0", w._bg_reap_all() == 0)

# ── 14. the hooks that make this safe to ship ────────────────────────────────
print("\n=== the reap hooks and the pump ===")
SRC = pathlib.Path("deskpilot.py").read_text(encoding="utf-8")
lines = SRC.split("\n")


def enclosing(needle):
    """The def that contains the (single) occurrence of needle, or None."""
    hits = [k for k, l in enumerate(lines) if needle in l and "def _bg_" not in l]
    if len(hits) != 1:
        return "AMBIGUOUS(%d)" % len(hits)
    for j in range(hits[0], -1, -1):
        if re.match(r"^    def ", lines[j]):
            return lines[j].strip()
    return None


check("on_close reaps background commands", str(enclosing("self._bg_reap_all()")).startswith(
      "def on_close"), enclosing("self._bg_reap_all()"))
check("delete_chat reaps this chat's commands", str(enclosing("self._bg_reap_all(cid)")).startswith(
      "def delete_chat"), enclosing("self._bg_reap_all(cid)"))
check("the reap is BEFORE the record is popped, so the abort is recorded against a live chat",
      SRC.index("self._bg_reap_all(cid)") < SRC.index('self.chats["chats"].pop(cid, None)'))


def body_of(name):
    i = next((k for k, l in enumerate(lines) if re.match(r"^    def %s\b" % name, l)), None)
    if i is None:
        return ""
    for j in range(i + 1, len(lines)):
        l = lines[j]
        if l.strip() and re.match(r"^(    def |class |def )", l):
            return "\n".join(lines[i:j])
    return "\n".join(lines[i:])


check("Stop does NOT reap - surviving a Stop press is the whole point",
      "_bg_reap_all" not in body_of("stop_generation"),
      [l for l in body_of("stop_generation").split("\n") if "_bg_" in l])
check("the pump calls the tick through the SHARED drain, so Tk and web both get it",
      str(enclosing("self._bg_tick()")).startswith("def _poll_ui_queue"),
      enclosing("self._bg_tick()"))
_tk = next(k for k, l in enumerate(lines) if "self._bg_tick()" in l)
check("the tick is wrapped, so a stuck child cannot stop the heartbeat the watchdog stamps",
      any("try:" in lines[j] for j in range(_tk - 4, _tk)),
      lines[_tk - 4:_tk + 3])
check("and the reap hooks are wrapped, so shutdown is never blocked by a stuck child",
      body_of("on_close").count("_bg_reap_all") == 1
      and "except Exception" in body_of("on_close"))

# ── 15. plan mode refuses both ───────────────────────────────────────────────
print("\n=== plan mode ===")
i = SRC.find("PLAN_ALLOWED_TOOLS = frozenset({")
blk = SRC[i:SRC.find("})", i)]
check("run_background is NOT plan-allowed", '"run_background"' not in blk)
check("processes is NOT plan-allowed", '"processes"' not in blk)
check("the set is not merely empty (read-only tools still are)",
      '"read_local_file"' in blk and '"search_files"' in blk)

# ── 16. registration ─────────────────────────────────────────────────────────
print("\n=== registration ===")
NEW = ("run_background", "processes")
# TOOLS holds (name, label) TUPLES, so `name in app.TOOLS` is always False - that is how this check
# first failed. Compare against the first element, the way the label map below already does.
check("both tools are registered", all(any(t == x[0] for x in app.TOOLS) for t in NEW),
      [t for t in NEW if not any(t == x[0] for x in app.TOOLS)])
check("both have schemas", all(t in app.TOOL_SCHEMAS for t in NEW))
check("both have a default permission", all(t in app.DEFAULT_PERMS for t in NEW))
_labels = {t[0]: t[1] for t in app.TOOLS if isinstance(t, tuple)}
check("both carry a tool-strip label", all(t in _labels for t in NEW), sorted(_labels)[:4])
pos = {n: i2 for i2, n in enumerate(app.TOOL_SCHEMAS)}
check("they were APPENDED, never inserted (array order is what the KV prefix hashes)",
      pos["run_background"] > pos["delegate_task"] and pos["processes"] > pos["run_background"],
      [pos["delegate_task"], pos["run_background"], pos["processes"]])
sch = app.TOOL_SCHEMAS["run_background"]["function"]
check("run_background takes NO timeout parameter (nothing could enforce one)",
      "timeout" not in sch["parameters"]["properties"], list(sch["parameters"]["properties"]))
check("command is required", sch["parameters"]["required"] == ["command"],
      sch["parameters"]["required"])
check("its description warns it will not report completion",
      "will NOT be told when it finishes" in sch["description"], sch["description"][:200])
check("and points at the processes tool", "processes" in sch["description"])
check("and says Stop does not kill it", "NOT killed by the Stop button" in sch["description"],
      sch["description"][:300])
check("and says it dies with the app", "killed when DeskPilot closes" in sch["description"])
psch = app.TOOL_SCHEMAS["processes"]["function"]
check("processes offers exactly list/output/kill",
      psch["parameters"]["properties"]["action"]["enum"] == ["list", "output", "kill"],
      psch["parameters"]["properties"]["action"])
check("processes requires nothing (list is the default)",
      "required" not in psch["parameters"], list(psch["parameters"]))

# ── 17. the bridge methods the page calls ────────────────────────────────────
print("\n=== the bridge ===")
for m in ("panel_bg_output", "panel_bg_kill"):
    check("Api.%s exists" % m, callable(getattr(web_main.Api, m, None)))
# Ownership is enforced in the bridge too, because _bg_kill itself has no chat filter.
api = web_main.Api(w)
_kreply = w._tool_run_background(command="ping -n 15 127.0.0.1 > nul")
w._run_chat_id = CID
w.current_chat_id = CID
# id from the reply, not sorted(registry)[-1]: bg10 sorts before bg2 as a string.
kid = re.search(r"background command (bg\d+)", _kreply).group(1)
w.current_chat_id = "not-this-chat"
gk = api.panel_bg_kill(kid)
check("the bridge refuses to stop another conversation's job",
      gk.get("ok") is False and "different conversation" in str(gk.get("error")), gk)
check("and the job survived that attempt", w._bg_get(kid).alive())
w.current_chat_id = CID
gk2 = api.panel_bg_kill("bg99999")
check("an unknown id through the bridge is an answer, not a crash",
      gk2.get("ok") is False, gk2)
w._bg_reap_all(CID)

# ── 17b. the key really arrives through the runtime path, not just the source ─
print("\n=== chrome state (runtime, not a source grep) ===")
# A grep for the key name would pass while the value was wrong or the call raised; this calls the
# function the pump actually ships to the page.
_last = w._tool_run_background(command="ping -n 14 127.0.0.1 > nul")
# The id is read out of the reply, not derived: registry keys are bg1..bgN and a string sort puts
# bg10 before bg2, so `sorted(registry)[-1]` would be wrong the moment this suite passes nine jobs.
st = w._chrome_state()
check("_chrome_state() answers a dict", isinstance(st, dict), type(st))
check("it carries panel_bg", "panel_bg" in st, sorted(k for k in st if k.startswith("panel")))
check("panel_bg is a list of rows", isinstance(st.get("panel_bg"), list), type(st.get("panel_bg")))
check("and it holds the live job for THIS conversation",
      [x["id"] for x in st.get("panel_bg") or []]
      == [re.search(r"background command (bg\d+)", _last).group(1)],
      st.get("panel_bg"))
check("panel_bg is JSON-serialisable (it crosses the bridge)",
      json.loads(json.dumps(st.get("panel_bg"))) == st.get("panel_bg"), st.get("panel_bg"))
w._bg_reap_all(CID)

# ── 18. no leaked processes ──────────────────────────────────────────────────
print("\n=== nothing is left running ===")
time.sleep(0.3)
left = [(kk, vv.alive()) for kk, vv in w._bg_registry().items() if vv.alive()]
check("every job this suite started is reaped", left == [], left)
w.on_close()
check("on_close runs clean with the hooks in place", True)

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
