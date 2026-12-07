# -*- coding: utf-8 -*-
r"""Batch 11 (11a): the Live tab's backend - foreground output, published as it happens.

THE ONE CHECK THAT MATTERS. Everything else in this file can pass on an implementation that buffers
everything and publishes at the end. Only "bytes grows WHILE the process is still alive" distinguishes
streaming from buffering, so control c155 removes the publish hook and must turn THIS suite red.

Design facts this encodes (measured, see SCOPE_OF_WORK_live_tab_2026-11-12.md §9):
  * _run_cancellable already streams (reader threads read1(65536)); the hook only publishes.
  * 1 call site, 3 handlers: run_shell, run_javascript, generate_local_image.
  * Output never rides chrome - the row carries a byte COUNT, bytes come as deltas on demand.
  * Containment mirrors _bg_rows: another chat's row is refused, an empty chat id yields nothing.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

REAL_LAD = os.environ.get("LOCALAPPDATA", "")
tmp = Path(tempfile.mkdtemp(prefix="live_"))
os.environ["LOCALAPPDATA"] = str(tmp)          # before import: the app resolves its profile here
import deskpilot as app                        # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": "",
             "file_workspace": str(tmp)})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR, app.BACKUP_DIR, app.GEN_DIR = tmp, tmp / "b", tmp / "g"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")
import web_main                                # noqa: E402

web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:300]))
    ok += bool(cond)
    fail += (not cond)


def reset(cid="c1"):
    w._live_runs = {}
    w._live_seq = 0
    w._live_sid_pending = ""
    w._run_chat_id = cid
    w.current_chat_id = cid
    w._live_call = None


def begin(name="run_shell", args=None, cid="c1"):
    reset(cid)
    w._live_call = {"name": name, "args": args or {"command": "echo hi"}}
    return w._live_begin()


# ── 1. the registry, and what a row is allowed to contain ───────────────────
print("=== 1. registration ===")
r = begin()
check("_live_begin returns a row", r is not None)
check("the row is registered under its id", w._live_runs.get(r.id) is r)
check("kind maps run_shell -> shell", r.kind == "shell", r.kind)
check("summary is the first line of the command", r.summary == "echo hi", r.summary)
check("state starts at running", r.state == "running")
check("chat id is captured for containment", r.chat_id == "c1", r.chat_id)
# begin() resets, so a second row needs a direct second call.
w._live_call = {"name": "run_javascript", "args": {"code": "x"}}
r_b = w._live_begin()
check("a second begin() registers a second row under a different id",
      r_b is not None and r_b.id != r.id and len(w._live_runs) == 2,
      (r.id, r_b.id if r_b else None, list(w._live_runs)))
reset()
check("with _live_call None, _live_begin returns None", w._live_begin() is None)
w._live_call = {"name": "read_local_file", "args": {"path": "x"}}
check("a non-streaming tool creates no row", w._live_begin() is None)
w._live_call = {"name": "run_shell", "args": None}
check("non-dict args do not raise", w._live_begin() is not None)
w._live_call = {"name": "run_javascript", "args": {"code": "console.log(1)\nmore"}}
rj = w._live_begin()
check("run_javascript -> kind javascript", rj.kind == "javascript", rj.kind)
check("summary stops at the first line", rj.summary == "console.log(1)", rj.summary)
w._live_call = {"name": "generate_local_image", "args": {"prompt": "a cat\non a mat"}}
ri = w._live_begin()
check("generate_local_image -> kind image (the 3rd streaming tool)",
      ri.kind == "image" and ri.summary == "a cat", (ri.kind, ri.summary))
check("LIVE_STREAM_TOOLS names exactly the three handlers that reach _run_cancellable",
      set(app.LIVE_STREAM_TOOLS) == {"run_shell", "run_javascript", "generate_local_image"},
      app.LIVE_STREAM_TOOLS)

print("\n=== 2. a row carries a COUNT, never the bytes ===")
reset()
r = begin()
r.publish(b"x" * 5000)
row = w._live_rows("c1")[0]
check("the row reports bytes", row["bytes"] == 5000, row)
check("the row has no output field", "output" not in row, sorted(row))
check("the row is small enough to ride chrome", len(json.dumps(row)) < 400, len(json.dumps(row)))
blob = json.dumps(w._chrome_state().get("panel_live"))
check("chrome's panel_live contains no output bytes", "xxxx" not in blob, blob[:200])
check("_live_rows('') returns nothing, not every chat's rows", w._live_rows("") == [])
check("another chat sees nothing", w._live_rows("other") == [])
check("this chat sees its own row", len(w._live_rows("c1")) == 1)

print("\n=== 3. the cap is announced, never silently clipped ===")
reset()
r = begin()
r.publish(b"y" * (app.LIVE_TAIL_CAP + 4096))
check("bytes stops at the cap", r.bytes == app.LIVE_TAIL_CAP, r.bytes)
check("the overflow is counted as dropped", r.dropped == 4096, r.dropped)
out = w._panel_live_output(r.id, 0)
check("the fetch reports the truncation in note", "dropped" in out["note"], out["note"])
check("and still returns ok with the kept head", out["ok"] is True and len(out["output"]) > 0)
reset()
r = begin()
r.publish(b"z" * 100)
check("an uncapped command reports no note", w._panel_live_output(r.id, 0)["note"] == "")

print("\n=== 4. deltas: never a resend ===")
reset()
r = begin()
r.publish(b"AAAA")
first = w._panel_live_output(r.id, 0)
check("first fetch returns the head", first["output"] == "AAAA", first)
check("and the next offset", first["next"] == 4, first["next"])
r.publish(b"BBBB")
second = w._panel_live_output(r.id, first["next"])
check("second fetch returns ONLY what is new", second["output"] == "BBBB", second)
check("offset advanced", second["next"] == 8, second["next"])
third = w._panel_live_output(r.id, second["next"])
check("fetching with nothing new returns empty, not a re-send", third["output"] == "", third)
check("a since beyond the tail is clamped, not an exception",
      w._panel_live_output(r.id, 99999)["output"] == "")
check("a garbage since is treated as 0 rather than raising",
      w._panel_live_output(r.id, "nonsense")["output"] == "AAAABBBB")
check("an unknown id is refused with a note, not a crash",
      w._panel_live_output("nope", 0)["ok"] is False)

print("\n=== 5. containment on the FETCH, not just the row list ===")
reset("c1")
r = begin(cid="c1")
r.publish(b"secret output")
w.current_chat_id = "c2"
denied = w._panel_live_output(r.id, 0)
check("another chat cannot fetch the tail by guessing the id",
      denied["ok"] is False and denied["output"] == "", denied)
check("and is told why", "another conversation" in denied["note"], denied["note"])
w.current_chat_id = "c1"
check("the owning chat can", w._panel_live_output(r.id, 0)["output"] == "secret output")

print("\n=== 6. state transitions, including the lazy poll ===")
reset()
r = begin()
r.proc = None
w._live_rows("c1")
check("a row with no process is left alone by settle()", r.state == "running")
w._live_finish(r, 0)
check("rc 0 -> ok", r.state == "ok" and r.rc == 0)
w._live_finish(r, 3)
check("settle does not overwrite a settled row", r.state == "ok", r.state)
reset()
r = begin()
w._live_finish(r, None)
check("None rc -> killed, NOT reported as success", r.state == "killed" and r.rc is None, r)
reset()
r = begin()
fake = subprocess.Popen(["cmd", "/c", "exit 7"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
time.sleep(1.2)
r.proc = fake
check("before settle it still claims running", r.state == "running")
rows = w._live_rows("c1")
check("lazy poll notices the exit without anyone calling _live_finish",
      rows[0]["state"] == "error" and rows[0]["rc"] == 7, rows[0])

print("\n=== 7. the sid link to the transcript drawer, in BOTH orders ===")
# begin() resets _live_sid_pending, so these drive _live_begin directly - otherwise the helper
# silently deletes the thing under test and the check passes for the wrong reason.
# Order A: the pump thread mints the drawer first (the normal case - the worker _post()s the
# drawer, then the tool runs). _live_begin must claim the pending sid.
reset()
w._ui_tool_output_start("run_shell")
pending = w._live_sid_pending
check("_ui_tool_output_start stashes a pending sid", pending.startswith("acc_"), pending)
w._live_call = {"name": "run_shell", "args": {"command": "x"}}
rA = w._live_begin()
check("_live_begin claims the pending sid", rA.sid == pending, (rA.sid, pending))
check("and the pending slot is emptied so the NEXT command cannot steal it",
      w._live_sid_pending == "")
w._live_call = {"name": "run_shell", "args": {"command": "y"}}
rA2 = w._live_begin()
check("a second command does NOT inherit the first command's sid", rA2.sid == "",
      (rA2.sid, pending))
# Order B: the worker registers first, then the pump mints the drawer.
reset()
w._live_call = {"name": "run_shell", "args": {"command": "z"}}
rB = w._live_begin()
check("a row starts with no sid", rB.sid == "")
w._ui_tool_output_start("run_shell")
stamped = w._live_sid_pending   # read BEFORE the stamp clears it: the slot is single-use
check("_ui_tool_output_start stamps an already-registered row", rB.sid != "",
      (rB.sid, stamped))
check("the sid is the accordion id the transcript uses", rB.sid.startswith("acc_"), rB.sid)
check("stamping CONSUMES the handoff slot (single-use, so the next command cannot claim it)",
      w._live_sid_pending == "", w._live_sid_pending)
reset()
w._live_call = {"name": "run_shell", "args": {"command": "a"}}
first = w._live_begin()
w._ui_tool_output_start("run_shell")
w._live_call = {"name": "run_shell", "args": {"command": "b"}}
second = w._live_begin()
check("a second running row is not stamped with the first row's sid",
      second.sid == "" and first.sid != "", (first.sid, second.sid))

print("\n=== 8. clearing ===")
reset()
a = begin()
w._live_finish(a, 0)
# begin() resets the registry, so the second row must be registered directly or it replaces the
# first and "two rows" can never be true.
w._live_call = {"name": "run_javascript", "args": {"code": "x"}}
b = w._live_begin()
check("two rows now", len(w._live_rows("c1")) == 2, w._live_rows("c1"))
n = w._live_clear()
check("clear removes only finished rows", n == 1, n)
check("the running row survives being cleared", len(w._live_rows("c1")) == 1
      and w._live_rows("c1")[0]["state"] == "running")
w._live_finish(b, 0)
check("then the finished one can go too", w._live_clear() == 1 and w._live_rows("c1") == [])
reset()
check("clearing an empty registry is a no-op, not an error", w._live_clear() == 0)

print("\n=== 9. finished rows age out (no unbounded growth) ===")
reset()
for i in range(app.LIVE_KEEP_RUNS + 6):
    rr = begin("run_shell", {"command": "c%d" % i})
    w._live_finish(rr, 0)
check("at most LIVE_KEEP_RUNS finished rows are retained",
      len(w._live_rows("c1")) <= app.LIVE_KEEP_RUNS, len(w._live_rows("c1")))

print("\n=== 10. THE STREAMING CHECK: bytes grow while the process is alive ===")
reset()
w._live_call = {"name": "run_shell", "args": {"command": "stream"}}
# Do NOT pre-register: _run_cancellable calls _live_begin itself, so pre-registering makes TWO rows
# and the bytes land on the one this test is not looking at. (Caught by this suite on first run -
# the failure mode is a check that silently measures an always-empty row.)
check("nothing registered before the command starts", w._live_rows("c1") == [])
# A real subprocess that prints twice with a gap, so "alive" and "produced" are separable.
cmd = ["cmd", "/c", "echo FIRST & ping -n 4 127.0.0.1 >nul & echo SECOND"]
done = {}


def go():
    done["cp"] = w._run_cancellable(cmd, 30.0, live=True)


th = threading.Thread(target=go, daemon=True)
th.start()
seen, states, samples = [], [], []
deadline = time.time() + 20
while time.time() < deadline and not done:
    rows = w._live_rows("c1")
    if rows:
        seen.append(rows[0]["bytes"])
        states.append(rows[0]["state"])
        # Liveness recorded INSIDE the loop. Asserting `not done` after th.join() is a tautology -
        # the thread has necessarily finished by then, which is exactly how this check first failed.
        samples.append((rows[0]["bytes"], not done))
    time.sleep(0.2)
th.join(timeout=30)
mid = [s for s in seen if s > 0]
check("a row appeared once the command started", bool(seen), seen[:12])
check("output was published WHILE the process was still running (this is the feature)",
      any(b > 0 and alive for b, alive in samples), samples[:12])
check("the byte count grew over successive polls (not one lump at the end)",
      len(set(mid)) >= 2, seen[:12])
# Sampled INSIDE the poll loop: an assertion evaluated after the command returns is a tautology
# dressed as a check, because the state has already moved on by then.
check("a sample showed bytes visible while the row still said running",
      any(s == "running" and b > 0 for s, b in zip(states, seen)), list(zip(states, seen))[:12])
cp = done.get("cp")
check("the command completed normally", cp is not None and cp.returncode == 0,
      cp.returncode if cp else None)
check("its stdout is intact for the tool result", "FIRST" in (cp.stdout or "")
      and "SECOND" in (cp.stdout or ""), repr(cp.stdout)[:120] if cp else None)
rows = w._live_rows("c1")
check("after the fact the row reports ok", rows and rows[0]["state"] == "ok", rows)
tail = w._panel_live_output(rows[0]["id"], 0)["output"]
check("and the tail holds the whole output", "FIRST" in tail and "SECOND" in tail, tail[:160])

print("\n=== 11. a cancelled command is reported as killed, not as 0 ===")
reset()
w._live_call = {"name": "run_shell", "args": {"command": "sleepy"}}
ev = threading.Event()
done2 = {}
th2 = threading.Thread(target=lambda: done2.update(
    cp2=w._run_cancellable(["cmd", "/c", "ping -n 20 127.0.0.1 >nul"], 30.0, abort=ev.is_set,
                           live=True)), daemon=True)
th2.start()
time.sleep(1.5)
rows_before = w._live_rows("c1")
check("the long command is tracked while it runs",
      len(rows_before) == 1 and rows_before[0]["state"] == "running", rows_before)
ev.set()
th2.join(timeout=30)
check("the cancelled run returned None", done2.get("cp2") is None)
rows_after = w._live_rows("c1")
check("and the row says killed", rows_after and rows_after[0]["state"] == "killed", rows_after)
check("with no fake exit code", rows_after and rows_after[0]["rc"] is None, rows_after)

print("\n=== 12. live=False leaves the old path untouched ===")
reset()
w._live_call = {"name": "run_shell", "args": {"command": "x"}}
cp3 = w._run_cancellable(["cmd", "/c", "echo plain"], 20.0, live=False)
check("live=False still runs the command", cp3 is not None and "plain" in (cp3.stdout or ""))
check("and registers nothing", w._live_rows("c1") == [], w._live_rows("c1"))

print("\n=== 13. the registry never breaks a command ===")
reset()
w._live_call = "not a dict"          # a corrupted gate must not stop a command
check("a malformed gate returns None instead of raising", w._live_begin() is None)
cp4 = w._run_cancellable(["cmd", "/c", "echo survives"], 20.0)
check("and the command still runs", cp4 is not None and "survives" in (cp4.stdout or ""))

print("\n=== 14. a PYTHON child streams even when it never flushes ===")
# Section 10 cannot catch the bug the owner reported, because `cmd /c echo` flushes per
# command. The owner's screenshot (2026-11-14) showed a RUNNING card at "0 captured", and
# the cause was on the Python side: a child printing to a PIPE block-buffers its stdout,
# so nothing reaches us until the buffer fills or the process exits. Measured before the
# fix: a child printing every 0.35 s WITHOUT flush held 0 bytes until 4.36 s of a 4.51 s
# run. _child_env() sets PYTHONUNBUFFERED - Python-only, so it cannot change what any other
# tool does. Asserted as behaviour, not as an env var: dropping env= from the Popen puts the tab
# back to looking dead for exactly the long Python commands (training runs, downloads, probes) it
# most needs to show.
#
# ⚠ AND THE ENVIRONMENT HAS TO BE CLEANED FOR THAT TO BE TRUE. Every suite here is launched
# `py -3 -u`, which puts PYTHONUNBUFFERED=1 in this process's own env, and a Popen with no env=
# INHERITS it. Measured 2026-11-15: the unflushed child gave first bytes at 0.03 s with the
# inherited env, 4.23 s once PYTHONUNBUFFERED was removed from it, and 0.03 s again with it put
# back explicitly. So for months this check passed on the launcher's flag rather than on
# _child_env(), and negative control c193 (delete env=) came back GREEN - a control that cannot
# fail is worse than no control, because it reads as coverage. Strip the var around the run so the
# check measures the code, and keep the strip local to this section so nothing else changes shape.
_UNBUF_WAS = os.environ.pop("PYTHONUNBUFFERED", None)
reset()
BUF = Path(tempfile.mkdtemp(prefix="livebuf_")) / "chatter.py"
BUF.write_text("import time\n"
               "for i in range(12):\n"
               "    print('LINE %d' % i)\n"          # no flush=True, on purpose
               "    time.sleep(0.35)\n", encoding="utf-8")
w._live_call = {"name": "run_shell", "args": {"command": "chatter"}}
box = {}


def go_buf():
    box["cp"] = w._run_cancellable([sys.executable, str(BUF)], 30.0, live=True)


th_b = threading.Thread(target=go_buf, daemon=True)
th_b.start()
t0 = time.time()
seen_b = []
stripped = []
try:
    while th_b.is_alive():
        # recorded, not assumed: the whole point of this section is that it must fail when the
        # strip is not in effect, so it has to observe the strip rather than trust the pop above.
        stripped.append("PYTHONUNBUFFERED" not in os.environ)
        rb = w._live_rows("c1")
        if rb:
            seen_b.append((round(time.time() - t0, 2), rb[0]["bytes"], rb[0]["state"]))
        time.sleep(0.15)
    th_b.join(timeout=30)
finally:
    if _UNBUF_WAS is not None:
        os.environ["PYTHONUNBUFFERED"] = _UNBUF_WAS
check("the child ran with NO inherited PYTHONUNBUFFERED (else this section is the old vacuous one)",
      bool(stripped) and all(stripped), (len(stripped), _UNBUF_WAS))
check("and the var is restored afterwards, so later sections keep their old behaviour",
      os.environ.get("PYTHONUNBUFFERED") == _UNBUF_WAS, os.environ.get("PYTHONUNBUFFERED"))
running_bytes = [s for s in seen_b if s[2] == "running" and s[1] > 0]
check("the unflushed child ran", box.get("cp") is not None
      and box["cp"].returncode == 0, box.get("cp"))
check("bytes arrived WHILE it was still running", bool(running_bytes), seen_b[:10])
check("and early - inside the first second of a ~4 s command",
      bool(running_bytes) and running_bytes[0][0] < 1.5,
      running_bytes[0] if running_bytes else None)
check("the tail GREW across samples instead of arriving as one lump at exit",
      len({s[1] for s in running_bytes}) >= 3, sorted({s[1] for s in running_bytes}))
final_b = w._live_rows("c1")
check("every line reached the tail", final_b and final_b[0]["bytes"] >= 12 * 6,
      final_b)

print("\n=== 15. over the cap, the NEWEST bytes are kept and the cursor stays absolute ===")
# Two bugs live here and they hide each other. (a) The first implementation filled the buffer and
# discarded everything AFTER it, so a long command's card showed its startup noise forever and the
# error at the end - the line you actually wanted - was what got thrown away. (b) Fixing (a) by
# trimming the front breaks the cursor, because while nothing is trimmed the kept blob IS
# stream[0:bytes] and a blob-relative index equals a stream-absolute one. Section 4's delta tests
# cannot see either: they never reach the cap, so base stays 0 and both meanings give the same
# number. That is why this is a NEW section rather than a change to section 4.
reset()
r = begin()
r.publish(b"H" * 1000)                       # head: startup noise, the part that must go
# Overflow by MORE than the head, or some H's legitimately survive and "no H left" tests the
# arithmetic of the test rather than the trim. 2500 over means all 1000 H's plus 1500 T's go.
r.publish(b"T" * (app.LIVE_TAIL_CAP + 1500))
kept = w._panel_live_output(r.id, 0)
# Assert the fetch SUCCEEDED before asserting anything about its content. A denied or 'gone'
# fetch also carries a non-empty `note`, so a bare "note is truthy" check goes green on a
# refusal - which is exactly how a scratch harness hid a broken chat id here.
check("the fetch succeeded", kept.get("ok") is True, kept.get("state"))
check("the card still reports exactly the cap, not more", r.bytes == app.LIVE_TAIL_CAP, r.bytes)
check("the overflow is counted as dropped", r.dropped == 2500, r.dropped)
check("the KEPT TAIL ENDS with the newest bytes", kept["output"].endswith("T" * 500),
      kept["output"][-40:])
check("the head was trimmed away, not kept", "H" not in kept["output"], kept["output"][:40])
check("the cursor is ABSOLUTE, so it is past the dropped bytes", kept["next"] == r.dropped + app.LIVE_TAIL_CAP,
      (kept["next"], r.dropped))
check("end() and kept() differ once trimmed (the distinction is real)",
      r.end() == r.base + r.bytes and r.base > 0, (r.end(), r.base, r.bytes))
check("the fetch's own bytes field is what is HELD, not the cursor",
      kept["bytes"] == app.LIVE_TAIL_CAP, kept["bytes"])

# The regression that matters: a page holding a cursor from BEFORE the trim must get the whole
# kept tail, never a silent skip of `base` bytes.
r2 = begin()
r2.publish(b"A" * 200)
pre = w._panel_live_output(r2.id, 0)
check("pre-trim cursor equals the byte count", pre["next"] == 200, pre["next"])
r2.publish(b"B" * (app.LIVE_TAIL_CAP - 200 + 700))   # trims the front, drops the A's
post = w._panel_live_output(r2.id, pre["next"])
check("the second fetch succeeded", post.get("ok") is True, post.get("state"))
check("a stale cursor returns the kept tail, not a skipped slice",
      post["output"].startswith("B") and post["output"].endswith("B" * 100)
      and len(post["output"]) == app.LIVE_TAIL_CAP, len(post["output"]))
check("and nothing is lost between the two fetches", "A" not in post["output"],
      post["output"][:20])
# Then the normal incremental path still works AFTER a trim - the case section 4 could not cover.
nxt = w._panel_live_output(r2.id, post["next"])
check("after a trim, a fetch with the new cursor returns nothing (no re-send)",
      nxt["output"] == "", nxt["output"][:40])
r2.publish(b"LATE")
after = w._panel_live_output(r2.id, post["next"])
check("after a trim, only the bytes published since the cursor come back",
      after["output"] == "LATE", after["output"])
check("the cursor keeps advancing past the cap", after["next"] == post["next"] + 4,
      (after["next"], post["next"]))

os.environ["LOCALAPPDATA"] = REAL_LAD
print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
