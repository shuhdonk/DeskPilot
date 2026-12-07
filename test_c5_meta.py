# -*- coding: utf-8 -*-
r"""C5: per-message meta - `Nov 12, 2026 - 11:56:00 · took 11s · 37k tok`.

WHAT THE DATA ACTUALLY LOOKS LIKE (measured before building, because the SOW's framing was stale):
  * timestamp  - already shipped. 3,594 of 5,245 assistant messages carry `ts`.
  * duration   - NOT persisted on assistant turns. `dur` existed only on TOOL messages (439).
  * tokens     - captured mid-turn from `chunk.usage` for the context gauge, then thrown away.
                 `usage` was on 0 messages.
So C5 was a persistence job, not a renderer-contract job. The footer rides the same `dim` tag the
timestamp already uses, written by deskpilot.py into the transcript buffer.

THE TRAP THIS SUITE EXISTS TO CATCH. There are 8 sites appending a `"ts": ...` tail, and 7 are
assistant messages while the 8th is the TOOL append that carries its own explicit `"dur": _tool_dur`.
A single allow_multiple edit across the shared tail would have put `**turn_meta(...)` on the tool
message too - and because a duplicate key in a dict literal takes the LAST value, every tool's real
duration would have been silently overwritten by the turn's. The tool append is deliberately NOT
touched, and section 4 proves it both from the source and behaviourally.

Both render paths must agree or a turn reads differently before and after a reload - the failure
class this project already has a suite about (drawer colours fixed live, vanished on replay).
Section 6 asserts live and replay produce the SAME footer text in the SAME place.
"""
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SRC = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:280]))
    ok += bool(cond)
    fail += (not cond)


tmp = Path(tempfile.mkdtemp(prefix="c5_"))
REAL = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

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
import web_main                                                  # noqa: E402

web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()

# ── 1. turn_meta: the numbers, or nothing ──────────────────────────────────
print("=== 1. turn_meta ===")
check("no t0 gives no dur (older turns must not get a fabricated duration)",
      app.turn_meta(None, {"completion_tokens": 5}) == {"toks": 5},
      app.turn_meta(None, {"completion_tokens": 5}))
check("t0 gives dur in seconds", app.turn_meta(time.time() - 11.0, None) == {"dur": 11.0},
      app.turn_meta(time.time() - 11.0, None))
check("both present gives both", set(app.turn_meta(time.time() - 2.0,
      {"completion_tokens": 40})) == {"dur", "toks"})
check("no usage block gives NO toks rather than an estimate",
      app.turn_meta(time.time(), None) == {"dur": 0.0} or "toks" not in app.turn_meta(
          time.time(), None), app.turn_meta(time.time(), None))
check("zero completion_tokens is omitted, not shown as '0 tok'",
      "toks" not in app.turn_meta(time.time(), {"completion_tokens": 0}),
      app.turn_meta(time.time(), {"completion_tokens": 0}))
check("a string token count does not raise",
      "toks" not in app.turn_meta(time.time(), {"completion_tokens": "many"}),
      app.turn_meta(time.time(), {"completion_tokens": "many"}))
check("a non-dict usage does not raise",
      "toks" not in app.turn_meta(time.time(), "nonsense"))
check("a garbage t0 does not raise", app.turn_meta("not a time", None) == {},
      app.turn_meta("not a time", None))
check("a clock skew backwards is clamped to 0, never negative",
      app.turn_meta(time.time() + 500, None)["dur"] == 0.0,
      app.turn_meta(time.time() + 500, None))

# ── 2. turn_footer_text: formatting and omission ───────────────────────────
print("\n=== 2. turn_footer_text ===")
check("both fields render in order",
      app.turn_footer_text({"dur": 11.0, "toks": 37000}) == "took 11.0s \u00b7 37.0k tok",
      app.turn_footer_text({"dur": 11.0, "toks": 37000}))
check("sub-10s drops the decimal", app.turn_footer_text({"dur": 4.23}) == "took 4s",
      app.turn_footer_text({"dur": 4.23}))
check("under 1000 tokens is a plain count",
      app.turn_footer_text({"toks": 812}) == "812 tok", app.turn_footer_text({"toks": 812}))
check("exactly 1000 rolls to k", app.turn_footer_text({"toks": 1000}) == "1.0k tok",
      app.turn_footer_text({"toks": 1000}))
check("an old message with neither gives '' - no bare separator",
      app.turn_footer_text({"ts": "2026-01-01T00:00:00"}) == "",
      repr(app.turn_footer_text({"ts": "2026-01-01T00:00:00"})))
check("None message gives ''", app.turn_footer_text(None) == "")
check("a bool is not mistaken for a number",
      app.turn_footer_text({"dur": True, "toks": True}) == "",
      app.turn_footer_text({"dur": True, "toks": True}))
check("a negative duration is not shown", app.turn_footer_text({"dur": -3}) == "")
check("zero duration is shown (a fast real answer), not hidden as falsy",
      app.turn_footer_text({"dur": 0}) == "took 0s", app.turn_footer_text({"dur": 0}))

# ── 3. the wire: these keys must never reach the server ────────────────────
print("\n=== 3. stripped before sending ===")
check("dur is app-local", "dur" in app.APP_LOCAL_MSG_KEYS, app.APP_LOCAL_MSG_KEYS)
check("toks is app-local", "toks" in app.APP_LOCAL_MSG_KEYS, app.APP_LOCAL_MSG_KEYS)
msgs = [{"role": "user", "content": "hi", "ts": "2026-11-12T12:00:00"},
        {"role": "assistant", "content": "yo", "ts": "2026-11-12T12:00:05",
         "dur": 4.0, "toks": 120, "finish_reason": "stop"}]
prep = app._prepare_request_messages(json.loads(json.dumps(msgs)))
check("dur stripped from the outgoing request", all("dur" not in m for m in prep),
      [sorted(m) for m in prep])
check("toks stripped too", all("toks" not in m for m in prep))
check("ts stripped too (pre-existing rule still holds)", all("ts" not in m for m in prep))
check("content survives stripping", prep[1]["content"] == "yo", prep)

# ── 4. THE TRAP: tool messages keep their own duration ─────────────────────
print("\n=== 4. the tool append is NOT touched by turn_meta ===")
i = SRC.find('"dur": _tool_dur,')
check("found the tool append", i > 0)
block = SRC[i - 400:i + 400]
check("the tool append carries its own explicit dur", "_tool_dur" in block)
check("and does NOT spread turn_meta (a spread would overwrite it: last key wins)",
      "turn_meta" not in block, block[:200])
# Behaviourally: a tool message's dur must survive a round trip through the panel.
chat = {"id": "c1", "title": "T", "project": "", "messages": [
    {"role": "user", "content": "go", "ts": "2026-11-12T12:00:00"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "t1", "type": "function",
         "function": {"name": "run_shell", "arguments": '{"command":"x"}'}}],
     "ts": "2026-11-12T12:00:01", "dur": 99.0, "toks": 7},
    {"role": "tool", "tool_call_id": "t1", "name": "run_shell", "content": "out",
     "dur": 2.5, "ts": "2026-11-12T12:00:03"}]}
w.chats = {"order": ["c1"], "chats": {"c1": chat}}
w.current_chat = lambda: chat
w.current_chat_id = "c1"
rows = w._panel_shell(chat)
check("the Shell row keeps the TOOL's 2.5s, not the turn's 99s",
      rows and rows[0].get("dur") == 2.5, rows)

# ── 5. replay renders the footer from the stored message ───────────────────
print("\n=== 5. replay ===")
from transcript_buffer import TranscriptBuffer                   # noqa: E402
from transcript_html import HtmlRenderer                         # noqa: E402

w.chat_text = TranscriptBuffer()
w._configure_text_tags()
w.render_markdown_full("The answer.", "2026-11-12T12:00:05",
                       {"ts": "2026-11-12T12:00:05", "dur": 11.0, "toks": 37000})
h = HtmlRenderer(w.chat_text.tag_map()).render(w.chat_text)
plain = re.sub(r"<[^>]+>", "", h)
print("  replay text: %r" % plain[:160])
check("the date line is there", "Nov 12, 2026" in plain, plain[:160])
check("the footer is there", "took 11.0s" in plain and "37.0k tok" in plain, plain[:200])
check("the footer comes AFTER the answer, not on the date line",
      plain.index("The answer.") < plain.index("took 11.0s"), plain[:200])

w.chat_text = TranscriptBuffer()
w._configure_text_tags()
w.render_markdown_full("Old answer.", "2026-11-12T12:00:05",
                       {"ts": "2026-11-12T12:00:05"})
plain2 = re.sub(r"<[^>]+>", "", HtmlRenderer(w.chat_text.tag_map()).render(w.chat_text))
check("an old message replays with the date and NO footer",
      "Nov 12, 2026" in plain2 and "took" not in plain2 and "\u00b7" not in plain2,
      plain2[:160])

# ── 6. live and replay must agree ─────────────────────────────────────────
print("\n=== 6. live/replay parity (the failure class this project has a suite about) ===")
meta = {"ts": "2026-11-12T12:00:05", "dur": 8.0, "toks": 1500}
w.chat_text = TranscriptBuffer()
w._configure_text_tags()
w._begin_assistant_block()
w._active_md.feed("The answer.\n")
w._ui_finish_active_md(meta)
live = re.sub(r"<[^>]+>", "", HtmlRenderer(w.chat_text.tag_map()).render(w.chat_text))
w.chat_text = TranscriptBuffer()
w._configure_text_tags()
w.render_markdown_full("The answer.", meta["ts"], meta)
replay = re.sub(r"<[^>]+>", "", HtmlRenderer(w.chat_text.tag_map()).render(w.chat_text))
foot_live = [l.strip() for l in live.split("\n") if "took" in l]
foot_replay = [l.strip() for l in replay.split("\n") if "took" in l]
print("  live:   %r" % foot_live)
print("  replay: %r" % foot_replay)
check("both produce a footer", bool(foot_live) and bool(foot_replay), (live[:200], replay[:200]))
check("with identical text", foot_live == foot_replay, (foot_live, foot_replay))
check("and both sit after the answer",
      "The answer." in live and live.index("The answer.") < live.index("took"), live[:200])

# ── 7. the footer never leaks into what compaction or the model sees ───────
print("\n=== 7. no feedback loop ===")
check("the footer is written to chat_text, which is a display buffer, not chat['messages']",
      "chat_text.insert" in SRC[SRC.find("def _ui_finish_active_md"):
                               SRC.find("def _ui_finish_active_md") + 1600])
check("nothing reads chat_text back into messages",
      not re.search(r'messages\.append\([^)]*chat_text\.get', SRC), "found a read-back")
check("render_markdown_full takes the stored message, not rendered text",
      "render_markdown_full(content, m.get(\"ts\"), m)" in SRC)

# ── 8. every step-ending path carries meta ─────────────────────────────────
print("\n=== 8. all step-end paths ===")
posts = re.findall(r"self\._post\((?:lambda mm=turn_meta\(t0, usage\): )?"
                   r"self\._ui_finish_active_md", SRC)
bare = re.findall(r"self\._post\(self\._ui_finish_active_md\)", SRC)
check("every posted finish carries meta", not bare, bare)
check("at least the four step-end paths are wired", len(posts) >= 4, len(posts))
check("the finally-flush path is one of them",
      "lambda mm=turn_meta(t0, usage): self._ui_finish_active_md(mm)" in SRC)

os.environ["LOCALAPPDATA"] = REAL
print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
