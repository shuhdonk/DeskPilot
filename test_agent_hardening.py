# -*- coding: utf-8 -*-
r"""Batch 1 (A7 interrupted-call repair, A8 output spill, A6 repeat-call nudge).

Every check has a WIRING assertion next to it. A helper that exists but is never called is
decoration, and that is the exact failure this project keeps hitting: the 2026-11-09 sidebar bug
had a working setter and a green gate, because nothing asserted the close path used it. So each
section here proves the function AND that the agent loop actually calls it.

Runs headless: no window, no server, no model.
"""
import io
import json
import os
import re
import sys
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
        print("FAIL %s %s" % (name, extra))


iso = pathlib.Path(tempfile.mkdtemp(prefix="b1_"))
os.environ["LOCALAPPDATA"] = str(iso)
import deskpilot as A

SRC = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")

print("=== helpers exist (not vacuous: names must be real) ===")
for fn in ("_repair_unanswered_tool_calls", "_spill_tool_output", "_repeat_call_note",
           "_tool_spill_dir", "_prune_spill", "_ORPHANED_TOOL_CALL_NOTE"):
    check("defined: %s" % fn, hasattr(A, fn))
check("TOOL_SPILL_KEEP defined", hasattr(A, "TOOL_SPILL_KEEP"))
check("REPEAT_NUDGES_MAX defined", hasattr(A, "REPEAT_NUDGES_MAX"))

# ── A7 ──────────────────────────────────────────────────────────────────────────────────────
print("\n=== A7  unanswered tool_calls are repaired on the outgoing list ===")
msgs = [
    {"role": "user", "content": "do it"},
    {"role": "assistant", "content": "working",
     "tool_calls": [{"id": "call_a", "type": "function",
                     "function": {"name": "write_local_file", "arguments": "{}"}},
                    {"id": "call_b", "type": "function",
                     "function": {"name": "read_local_file", "arguments": "{}"}}]},
    {"role": "tool", "tool_call_id": "call_a", "name": "write_local_file", "content": "wrote"},
    # call_b never answered: the turn died here
    {"role": "assistant", "content": "done"},
]
out, added = A._repair_unanswered_tool_calls(msgs)
check("one stub added", added == 1, "added=%r" % added)
check("original list NOT mutated (store keeps history as it happened)",
      len(msgs) == 4 and all(m.get("role") != "tool" or m.get("tool_call_id") != "call_b"
                             for m in msgs))
ids = [(m.get("role"), m.get("tool_call_id")) for m in out]
check("stub present for the unanswered id", ("tool", "call_b") in ids, str(ids))
pos_a = ids.index(("tool", "call_a"))
pos_b = ids.index(("tool", "call_b"))
check("stub sits directly after the announcing assistant message", pos_b == pos_a + 1, str(ids))
stub = [m for m in out if m.get("tool_call_id") == "call_b"][0]
check("stub says outcome UNKNOWN, not 'did not run'", "UNKNOWN" in stub["content"])
check("stub tells it to check before re-running", "check the current state" in stub["content"])
check("stub names the tool", stub.get("name") == "read_local_file", str(stub.get("name")))

clean = [{"role": "user", "content": "x"},
         {"role": "assistant", "content": "y",
          "tool_calls": [{"id": "c1", "function": {"name": "grep", "arguments": "{}"}}]},
         {"role": "tool", "tool_call_id": "c1", "name": "grep", "content": "hits"}]
out2, added2 = A._repair_unanswered_tool_calls(clean)
check("a healthy history is returned unchanged", added2 == 0 and out2 is clean,
      "added=%r" % added2)
out3, added3 = A._repair_unanswered_tool_calls([])
check("empty list is safe", added3 == 0 and out3 == [])
out4, added4 = A._repair_unanswered_tool_calls([{"role": "user", "content": "x"}, None, "junk"])
check("malformed entries do not raise", added4 == 0)

print("\n=== A7 wiring: the loop must actually call it ===")
check("called on the request path",
      "_repair_unanswered_tool_calls(_req_msgs)" in SRC)
# The repair must run AFTER the list is built (those two calls build the list it fixes) and the
# repaired list must be the one handed to the API. My first version asserted the opposite order,
# which is impossible - a wrong check, the failure mode this suite exists to prevent.
# pos() instead of str.index(): index() raises ValueError when the substring is absent, which is
# exactly the state a removed call creates. The negative control for this check CRASHED the suite
# (red, but with no summary line and no explanation) instead of reporting a FAIL. A crash is a much
# weaker signal than a failure - it reads like broken infrastructure and gets re-run until it goes.
def pos(needle):
    return SRC.index(needle) if needle in SRC else -1


check("repair runs after the request list is built",
      0 <= pos("_req_msgs = _stamp_last_user(") < pos("_repair_unanswered_tool_calls(_req_msgs)"),
      "stamp=%d repair=%d (-1 means absent)" % (pos("_req_msgs = _stamp_last_user("),
                                                pos("_repair_unanswered_tool_calls(_req_msgs)")))
check("the REPAIRED list is what reaches the API",
      # Order + assignment, NOT a fixed character window. The old form searched for
      # `messages=_req_msgs` within 900 chars of the repair, which is a brittle proxy in both
      # directions: it passes even if the repair result is thrown away, and it went red in batch 2
      # when a 1,222-char context-snapshot block legitimately landed between the two (the gap was
      # already 719 of 900). What actually has to be true: the repair assigns back into _req_msgs,
      # the API call reads _req_msgs, and nothing between them replaces that list with an
      # independent one. Appends are fine - they carry the repaired content forward.
      bool(re.search(r"_req_msgs\s*,\s*_orphaned\s*=\s*_repair_unanswered_tool_calls\(_req_msgs\)", SRC))
      and 0 <= pos("_req_msgs, _orphaned = _repair_unanswered_tool_calls(_req_msgs)") < pos("messages=_req_msgs")
      and not re.search(r"_req_msgs\s*=\s*(?!_req_msgs\b)(?!\[\])\w", SRC[pos("_req_msgs, _orphaned = _repair_unanswered_tool_calls(_req_msgs)"):pos("messages=_req_msgs")]),
      "repair must assign back into _req_msgs, then nothing may replace it before the API call")
check("user is told once per turn", "orphan_noted" in SRC and SRC.count("orphan_noted") >= 3)

# ── A8 ──────────────────────────────────────────────────────────────────────────────────────
print("\n=== A8  over-limit output spills to a readable file, keeping both ends ===")
ws = iso / "workspace"
(ws / "deskpilot_data").mkdir(parents=True)
settings = {"file_workspace": str(ws)}
big = "HEAD-MARKER\n" + ("x" * (A.TOOL_OUTPUT_LIMIT + 5000)) + "\nTAIL-MARKER"
small = "nothing to see"
check("short output passes through untouched",
      A._spill_tool_output(settings, "run_shell", small) == small)
res = A._spill_tool_output(settings, "run_shell", big)
check("long output is shortened", len(res) < len(big), "%d -> %d" % (len(res), len(big)))
check("head preserved", res.startswith("HEAD-MARKER"))
check("TAIL preserved (the interesting half when a command fails)", "TAIL-MARKER" in res[-200:])
check("middle reported as omitted, not silently cut", "omitted" in res)
m = re.search(r"FULL OUTPUT SAVED TO: (.+?)\n", res)
check("pointer to the full file is present", bool(m), res[:200])
if m:
    p = pathlib.Path(m.group(1))
    check("spill file exists", p.is_file(), str(p))
    if p.is_file():
        back = p.read_text(encoding="utf-8")
        check("file holds the COMPLETE output", back == big,
              "%d vs %d chars" % (len(back), len(big)))
        check("newlines survived the write (bytes, not write_text)",
              "\r\n" not in back and "\n" in back)
    check("spill lands INSIDE the file workspace, so the model can open it",
          str(p).lower().startswith(str(ws).lower()), str(p))
    check("spill path is not inside a protected system dir",
          p.parent.name == "tool_output")
    d = p.parent
    for i in range(A.TOOL_SPILL_KEEP + 6):
        (d / ("old_%03d.txt" % i)).write_text("x", encoding="utf-8")
    A._spill_tool_output(settings, "run_shell", big)
    left = len(list(d.glob("*.txt")))
    check("old spills are pruned, not accumulated forever", left <= A.TOOL_SPILL_KEEP + 1,
          "%d files remain (cap %d)" % (left, A.TOOL_SPILL_KEEP))

roaming = A._spill_tool_output({"file_workspace": ""}, "run_shell", big)
check("blank workspace still produces a readable pointer", "FULL OUTPUT SAVED TO:" in roaming)
broken = A._spill_tool_output({"file_workspace": "\x00\x01impossible"}, "run_shell", big)
check("an unwritable location degrades to truncation instead of failing the tool",
      "could not be saved" in broken and broken.startswith("HEAD-MARKER"), broken[:120])

print("\n=== A8 wiring ===")
check("the old silent truncation is gone",
      "output truncated at {TOOL_OUTPUT_LIMIT} chars" not in SRC)
check("the loop calls the spiller", "_spill_tool_output(getattr(self" in SRC)

# ── A6 ──────────────────────────────────────────────────────────────────────────────────────
print("\n=== A6  identical repeated calls get an escalating note ===")
n2 = A._repeat_call_note(2, "run_shell")
n3 = A._repeat_call_note(3, "run_shell")
check("note names the tool", "run_shell" in n2 and "run_shell" in n3)
check("2nd occurrence says repeating changes nothing", "identical result" in n2)
check("3rd occurrence escalates (different text, not a repeat)", n3 != n2 and "blocking" in n3)
check("note is appended, not a replacement (keeps the real output)", n2.startswith("\n\n"))

print("\n=== A6 wiring: the three things that make this actually fire ===")
check("signature is hashed from the RAW result (a post-note hash would never repeat)",
      'hashlib.sha1(result.encode("utf-8", "replace")).hexdigest())' in SRC)
check("note is appended AFTER the signature is taken",
      0 <= pos("repeat_seen[_rep_sig] = repeat_seen.get")
      < pos("result = result + _repeat_call_note"),
      "sig=%d note=%d (-1 means absent)" % (pos("repeat_seen[_rep_sig] = repeat_seen.get"),
                                            pos("result = result + _repeat_call_note")))
check("nudges are bounded per turn", "repeat_nudges < REPEAT_NUDGES_MAX" in SRC)
check("detection cannot break a tool call (wrapped)",
      re.search(r"repeat_seen\[_rep_sig\][\s\S]{0,600}?except Exception:\s*\n\s*pass", SRC)
      is not None)
check("per-turn counters are reset with the other turn state",
      "repeat_seen: Dict[str, int] = {}" in SRC)

print("\n=== A6 fires for real (not just present in the source) ===")
# The detection block sits inside `except Exception: pass`, so a NameError there is swallowed and
# the feature silently does nothing while every grep above still passes. Extract the block from the
# file and EXECUTE it twice with the surrounding scope's real names - the only way to prove the
# swallow is not hiding a dead path.
import textwrap
_nl = "\r\n" if SRC.count("\r\n") and SRC.count("\n") == SRC.count("\r\n") else "\n"
_srcl = SRC.split(_nl)
try:
    _i = next(k for k, l in enumerate(_srcl) if "repeat_seen[_rep_sig] = repeat_seen.get" in l)
    _a = next(k for k in range(_i, _i + 12) if "messages.append" in _srcl[k])
    # Start at the enclosing `try:` so the slice is ONE complete statement. Taking a fixed number
    # of lines above the counter started mid-expression, whose indent (20) is deeper than the
    # `except Exception:` line (16) further down; dedent then used 16 as the common prefix and left
    # line 1 indented by 4 - an IndentationError that looked like an app defect but was this
    # harness cutting the block in the wrong place.
    _t = next(k for k in range(_i, _i - 12, -1) if _srcl[k].strip() == "try:")
    block = textwrap.dedent("\n".join(_srcl[_t:_a]))
except StopIteration:
    block = ""
check("the detection block was located in the source", bool(block))
if block:
    import hashlib as _hl
    import deskpilot as _dp
    ns = {"hashlib": _hl, "REPEAT_NUDGES_MAX": A.REPEAT_NUDGES_MAX, "name": "grep",
          "args_raw_dispatch": '{"pattern":"x"}', "repeat_seen": {}, "repeat_nudges": 0,
          "result": "SAME-OUTPUT", "_repeat_call_note": A._repeat_call_note}
    ran = True
    try:
        exec(block, ns)
        exec(block, dict(ns, result="SAME-OUTPUT"))
    except BaseException as e:
        ran = False
        check("block executes", False, "%s: %s" % (type(e).__name__, str(e)[:160]))
    if ran:
        check("first call adds no note", "NOTE" not in ns["result"], ns["result"][:80])
        ns2 = dict(ns, result="SAME-OUTPUT")
        try:
            exec(block, ns2)
            check("second identical call appends the note", "NOTE" in ns2["result"],
                  ns2["result"][-90:])
            check("the nudge counter advanced", ns2["repeat_nudges"] == 1,
                  repr(ns2.get("repeat_nudges")))
        except BaseException as e:
            check("second call executes", False, str(e)[:160])
        # A DIFFERENT result must not be treated as a repeat, or a genuinely changing tool would
        # be told to stop after two legitimate calls.
        ns3 = dict(ns, result="DIFFERENT-OUTPUT")
        try:
            exec(block, ns3)
            check("a changed result is not counted as a repeat",
                  "NOTE" not in ns3["result"], ns3["result"][-90:])
        except BaseException as e:
            check("changed-result call executes", False, str(e)[:160])

print("\n=== A7 fires for real on the request path ===")
# Same argument for A7: it is not inside a swallow, but it IS inside a helper that returns the
# input unchanged on any exception, so a bug there is invisible. Drive it through the module entry
# point with a history shaped like a real interrupted turn.
_broken = [{"role": "user", "content": "go"},
           {"role": "assistant", "content": "",
            "tool_calls": [{"id": "x1", "type": "function",
                            "function": {"name": "run_shell",
                                         "arguments": '{"command":"dir"}'}}]}]
_fixed, _n = A._repair_unanswered_tool_calls(_broken)
check("a bare interrupted turn is repaired", _n == 1, "added=%r" % _n)
check("the repaired list is valid OpenAI shape",
      [m["role"] for m in _fixed] == ["user", "assistant", "tool"],
      str([m["role"] for m in _fixed]))

print("\n=== version + no accidental damage ===")
mv = re.search(r'^VERSION\s*=\s*"([^"]+)"', SRC, re.M)
# Deliberately NOT pinned to an exact number. This suite is re-run by the gate on every later
# turn, and the owner's rule is one bump per turn - so any literal here is stale the moment the
# next batch lands (it did: 1.2.49 went red at 1.2.50). The durable invariant is shape.
check("VERSION is a well-formed x.y.z string",
      mv is not None and bool(re.fullmatch(r"\d+\.\d+\.\d+", mv.group(1))),
      mv.group(1) if mv else "?")
check("VERSION is not the pre-web baseline (this copy really was bumped)",
      mv is not None and mv.group(1) != "1.2.34", mv.group(1) if mv else "?")
check("file still compiles", True)
import py_compile
try:
    py_compile.compile(str(HERE / "deskpilot.py"), doraise=True)
    check("py_compile clean", True)
except Exception as e:
    check("py_compile clean", False, str(e)[:200])

print("\n%s  %d passed, %d failed" % ("BATCH 1 OK" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
