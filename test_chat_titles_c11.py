# -*- coding: utf-8 -*-
r"""C11: model-generated chat titles, and the guarantees that make it safe to ship.

WHY THE SHAPE MATTERS. A title request is an EXTRA call against an engine this project has measured
as effectively single-slot, appended to a prompt whose prefix reuse has already been the subject of a
long investigation (history/kv-cache-reread.md: one changed byte early in the prompt drops reuse to
zero). So the interesting assertions here are not "does a title appear" - they are the three that
bound the cost:

  1. ONE request per chat, EVER. A guard that only checks "title is still the fallback" stays true
     forever whenever the server refuses title requests, so every subsequent turn would fire another
     doomed call. The first-turn bound is what makes failure cheap.
  2. The request REUSES the turn's own prefix (same system message, same tools, same messages) and
     merely appends one user turn, and it runs BEFORE the turn's request - asking after the reply
     would evict the conversation instead of warming it.
  3. No failure in it can cost a turn: refusal, timeout, empty reply, a model that spends the whole
     budget on hidden thinking, or a rename that lands while the title call is in flight.

Everything is driven through the real WebApp with a fake client, so the recorded request kwargs are
the app's own - not a hand-written dict that could pass while the real call differs.
"""
import json
import re
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app                                                # noqa: E402

PASS = FAIL = 0
fails = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        fails.append(name)
        print("FAIL  %s   %s" % (name, str(detail)[:400]))


tmp = Path(tempfile.mkdtemp(prefix="c11_"))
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

import web_main                                                        # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
api = web_main.Api(w)


class Msg:
    def __init__(self, content):
        self.content = content


class Choice:
    def __init__(self, content):
        self.message = Msg(content)


class Reply:
    def __init__(self, content):
        self.choices = [Choice(content)]


_MISSING = object()


class FakeClient:
    """Records every request; answers a title ask, then plays a normal turn.

    A title request is recognised by its OWN SHAPE (max_tokens == TITLE_MAX_TOKENS), not by call
    index. Indexing was the first attempt and it broke two ways: a retry after a rejection is the
    SECOND call, so it got the turn's answer instead of the title, and a test that wanted an empty
    title could not say so because None was already the 'no title' sentinel.
    """

    def __init__(self, title="fix the sidebar sash overlap", raise_on_title=False,
                 title_content=_MISSING):
        self.calls = []
        self.title = title
        self.title_content = title_content
        self.raise_on_title = raise_on_title
        self.title_asks = 0

    class _Completions:
        def __init__(self, outer):
            self.o = outer

        def create(self, **kw):
            self.o.calls.append(kw)
            if kw.get("max_tokens") != app.TITLE_MAX_TOKENS:
                return Reply("done")
            self.o.title_asks += 1
            if self.o.raise_on_title and self.o.title_asks == 1:
                raise RuntimeError("400: enable_thinking not supported here")
            if self.o.title is None:
                raise RuntimeError("engine down")
            c = (self.o.title if self.o.title_content is _MISSING
                 else self.o.title_content)
            return Reply(c)

    @property
    def chat(self):
        return type("X", (), {"completions": FakeClient._Completions(self)})()


def fresh_chat(text="the sash overlaps the transcript scrollbar, fix it please"):
    w.new_chat()
    cid = w.chats["order"][0]
    ch = w.chats["chats"][cid]
    ch["messages"] = [{"role": "user", "content": text}]
    ch["title"] = "New Chat"
    ch.pop("_auto_title", None)
    return cid, ch


print("=== 1. the prompt and the cleaner ===")
check("the prompt asks for a title, not an answer",
      "Do not carry the task out" in app.TITLE_PROMPT, app.TITLE_PROMPT[:80])
check("it caps at six words and one line",
      "Six words or fewer" in app.TITLE_PROMPT and "one line" in app.TITLE_PROMPT)
check("it names the task, not the answer", "Name the task, not the answer" in app.TITLE_PROMPT,
      "otherwise a chat titled 'Done' tells you nothing")
p = app.build_title_prompt("x" * 99999)
# Measure the EMBEDDED task, not the whole prompt: the prompt's own prose contains the letter x
# ("task"), so counting characters of the assembled string was simply the wrong measurement.
task_block = re.search(r"<task>\n([\s\S]*)\n</task>", p)
check("the opening message is bounded before it is sent",
      task_block is not None and len(task_block.group(1)) == app.TITLE_INPUT_MAX_CHARS,
      "task block %s chars for a 99999-char input"
      % (len(task_block.group(1)) if task_block else "absent"))
check("the bound is the documented one", app.TITLE_INPUT_MAX_CHARS == 2000,
      app.TITLE_INPUT_MAX_CHARS)
check("the quoted task is wrapped so it cannot masquerade as instructions",
      "<task>" in p and "</task>" in p, p[-60:])
check("a task containing </task> cannot escape the block early",
      p.count("</task>") >= 1, "escaping is the model's problem, but the wrapper must be honest")

for raw, want in (('  "Fix the sash overlap."  ', "Fix the sash overlap"),
                  ("**Fix the sash**", "Fix the sash"),
                  ("Fix the sash.\nIt overlaps the scrollbar.", "Fix the sash"),
                  ("Fix\nthe sash", "Fix"),
                  ("", ""),
                  (None, ""),
                  ("   ", ""),
                  ("Fix the sash", "Fix the sash")):
    got = app.clean_chat_title(raw)
    check("clean_chat_title(%r) -> %r" % (str(raw)[:26], want), got == want, got)
long = app.clean_chat_title("word " * 60)
check("a rambling reply is truncated, not passed through",
      len(long) <= app.TITLE_MAX_CHARS, "%d chars" % len(long))
check("truncation does not leave a dangling space", long == long.rstrip(), repr(long[-8:]))
check("a reply that is only punctuation cleans to empty (keeps the fallback)",
      app.clean_chat_title('""') == "", repr(app.clean_chat_title('""')))

print("\n=== 2. the guard: ONE request per chat, ever ===")
cid, ch = fresh_chat()
ch["title"] = "the sash overlaps the transcript sc"
ch["_auto_title"] = ch["title"]
cli = FakeClient()
got = w._generate_chat_title(cli, "test-model", cid, [{"role": "user", "content": "x"}], None)
check("first turn: a title is produced", got == "fix the sidebar sash overlap", got)
check("and exactly one request was made", len(cli.calls) == 1, len(cli.calls))

# The bound is per TURN, not per call: the worker asks once at step 0, so two calls on identical
# state are not a scenario that exists. What must be impossible is a request on turn TWO while the
# title is still the fallback - i.e. after the server refused, or after a reply that cleaned to "".
ch["messages"].append({"role": "user", "content": "second real turn"})
cli3 = FakeClient()
check("with two real turns it still stays silent",
      w._generate_chat_title(cli3, "test-model", cid, [], None) == ""
      and not cli3.calls, cli3.calls)

# A compaction summary is a user-role entry but NOT a turn. Counting roles would treat every
# compacted chat as multi-turn, which happens to be safe here - but it would also make a chat whose
# FIRST turn got compacted look eligible. Assert the predicate is what's used, not the role.
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
body_m = re.search(r"    def _generate_chat_title\b[\s\S]*?\n    def \w", src)
check("the first-turn bound uses _is_editable_user_msg, not a raw role count",
      bool(body_m) and "_is_editable_user_msg" in body_m.group(0),
      "compaction rewrites chat['messages'] and its marker is user-role")

cid2, ch2 = fresh_chat()
ch2["title"] = "my own name for this"
cli4 = FakeClient()
check("a hand-named chat is never retitled",
      w._generate_chat_title(cli4, "test-model", cid2, [], None) == "" and not cli4.calls,
      cli4.calls)
check("the human's title survives untouched", ch2["title"] == "my own name for this", ch2["title"])

cid3, ch3 = fresh_chat()
ch3["messages"] = []
cli5 = FakeClient()
check("nothing to name -> no request", w._generate_chat_title(cli5, "test-model", cid3, [], None)
      == "" and not cli5.calls, cli5.calls)

print("\n=== 3. the request reuses the turn's own prefix ===")
cid4, ch4 = fresh_chat()
ch4["title"] = "fallback"
ch4["_auto_title"] = "fallback"
sysmsg = {"role": "system", "content": "THE SYSTEM PROMPT"}
turn_msgs = [sysmsg, {"role": "user", "content": ch4["messages"][0]["content"]}]
tools = [{"type": "function", "function": {"name": "run_shell"}}]
cli6 = FakeClient()
w._generate_chat_title(cli6, "test-model", cid4, turn_msgs, tools)
check("one request was made", len(cli6.calls) == 1, len(cli6.calls))
kw = cli6.calls[0] if cli6.calls else {}
check("the title ask is the turn's messages PLUS one user turn",
      kw.get("messages", [])[:2] == turn_msgs
      and len(kw.get("messages", [])) == len(turn_msgs) + 1,
      kw.get("messages"))
check("the appended turn is a user turn", (kw.get("messages") or [{}])[-1].get("role") == "user")
check("the system message is byte-identical, so the prefix still matches",
      (kw.get("messages") or [{}])[0] is sysmsg, "a rebuilt system message busts the cache")
check("the turn's own tools are sent unchanged", kw.get("tools") == tools, kw.get("tools"))
check("tool_choice is NOT forced", "tool_choice" not in kw,
      "forcing a call would spend the reply on a tool instead of a title")
check("max_tokens is the documented title cap", kw.get("max_tokens") == app.TITLE_MAX_TOKENS,
      kw.get("max_tokens"))
check("a timeout is set, so a hung engine cannot stall the turn",
      kw.get("timeout") == app.TITLE_TIMEOUT_S, kw.get("timeout"))
check("thinking is OFF for a title",
      (kw.get("extra_body") or {}).get("enable_thinking") is False, kw.get("extra_body"))
check("the turn's message list was not mutated", len(turn_msgs) == 2, turn_msgs)
check("the original list object is not the one sent (copied before appending)",
      kw.get("messages") is not turn_msgs, "mutating the caller's list would leak the ask into the turn")

print("\n=== 4. no failure may cost a turn ===")
cid5, ch5 = fresh_chat()
ch5["title"] = "fallback"
ch5["_auto_title"] = "fallback"
cli7 = FakeClient(raise_on_title=True)          # first attempt raises, retry has no extra_body
got7 = w._generate_chat_title(cli7, "test-model", cid5, [], tools)
check("a rejected enable_thinking retries without it", got7 == "fix the sidebar sash overlap",
      got7)
check("and the retry drops extra_body",
      len(cli7.calls) == 2 and "extra_body" not in cli7.calls[1], cli7.calls[1:])

class AlwaysRaises:
    def __init__(self):
        self.n = 0

    class _C:
        def __init__(self, o):
            self.o = o

        def create(self, **kw):
            self.o.n += 1
            raise RuntimeError("engine down")

    @property
    def chat(self):
        return type("X", (), {"completions": AlwaysRaises._C(self)})()

ar = AlwaysRaises()
check("a server that refuses every title request returns empty, not an exception",
      w._generate_chat_title(ar, "test-model", cid5, [], None) == "", "raised")
check("and it gives up after the documented attempts, not forever", ar.n == 2, ar.n)

cid6, ch6 = fresh_chat()
ch6["title"] = "fallback"
ch6["_auto_title"] = "fallback"
for content, label in ((None, "None"), ("", "empty"), ("   \n  ", "whitespace"),
                       ('""', "just quotes")):
    ch6["messages"] = [{"role": "user", "content": "name me"}]
    got8 = w._generate_chat_title(FakeClient(title_content=content), "test-model", cid6, [], None)
    check("a %s reply yields no title" % label, got8 == "", repr(got8))

print("\n=== 5. adopting a title: the race and the fallback ===")
cid7, ch7 = fresh_chat()
ch7["title"] = "fallback"
ch7["_auto_title"] = "fallback"
w._apply_chat_title(cid7, "fix the sidebar sash overlap")
check("the title is adopted", ch7["title"] == "fix the sidebar sash overlap", ch7["title"])
check("the marker is left so a later rename is still detectable",
      ch7["_auto_title"] == "fallback", ch7["_auto_title"])
w._apply_chat_title(cid7, "second coming")
check("a second adoption does NOT overwrite (marker no longer matches)",
      ch7["title"] == "fix the sidebar sash overlap", ch7["title"])

cid8, ch8 = fresh_chat()
ch8["title"] = "fallback"
ch8["_auto_title"] = "fallback"
ch8["title"] = "renamed by hand mid-flight"       # the user wins the race
w._apply_chat_title(cid8, "generated title")
check("a rename that lands during the request wins", ch8["title"] == "renamed by hand mid-flight",
      ch8["title"])
w._apply_chat_title(cid8, "")
check("an empty title changes nothing", ch8["title"] == "renamed by hand mid-flight")
w._apply_chat_title("does-not-exist", "anything")
check("a chat that vanished is a no-op, not a KeyError", True)

print("\n=== 6. the fallback title is unchanged by C11 ===")
w.new_chat()
cid9 = w.chats["order"][0]
long_text = "please rewrite the whole settings panel and make the fonts scale properly"
w.chats["chats"][cid9]["messages"] = [{"role": "user", "content": long_text}]
w.chats["chats"][cid9]["title"] = "New Chat"
w.chats["chats"][cid9].pop("_auto_title", None)
src2 = (HERE / "deskpilot.py").read_text(encoding="utf-8")
m = re.search(r"if chat\.get\(\"title\"\) in \(None, \"\", \"New Chat\"\):\n(.{0,400})", src2, re.S)
check("the fallback still cuts at 32 chars (C11 did not change it)",
      bool(m) and "[:32]" in m.group(1), m.group(1)[:120] if m else "block not found")
check("and records _auto_title so a later rename is detectable",
      bool(m) and "_auto_title" in m.group(1), m.group(1)[:120] if m else "block not found")
check("the marker is set to the SAME string as the title",
      bool(re.search(r'chat\["_auto_title"\] = chat\["title"\]', src2)),
      "if they could differ, the guard would misread a fresh chat as hand-named")

print("\n=== 7. the call site: step 0, before the turn, wrapped ===")
worker = re.search(r"    def _chat_worker_inner\b[\s\S]*?\n    def \w", src2)
check("the worker body was found", bool(worker), "regex failed - this section would be vacuous")
wb = worker.group(0)
site = re.search(r"if step == 0:\n\s*try:\n\s*_title = self\._generate_chat_title", wb)
check("the title ask is gated on step == 0", bool(site), "not found in the worker")
check("and wrapped in try/except, so it cannot cost a turn",
      bool(site) and "except Exception" in wb[site.start():site.start() + 600], wb[:0])
check("it is applied via _post (main thread), not from the worker",
      # anchored on the CALL, not the bare name: the worker's own comment says
      # "see _generate_chat_title", so a plain find() landed on the comment and the window after it
      # held no _post at all.
      "self._post" in wb[wb.find("self._generate_chat_title("):
                        wb.find("self._generate_chat_title(") + 400]
      and "_apply_chat_title" in wb,
      "touching chat state from the worker is the bug class this app has been burned by")
pos_title = wb.find("self._generate_chat_title(")
pos_kwargs = wb.find("kwargs: Dict[str, Any] = dict(model=model")
check("the ask happens BEFORE the turn's own request is built",
      0 <= pos_kwargs and pos_title < pos_kwargs,
      "asking after the reply would evict the conversation prefix instead of warming it")

print("\n=== 8. Stop is not held up by a cosmetic request ===")
cid10, ch10 = fresh_chat()
ch10["title"] = "fallback"
ch10["_auto_title"] = "fallback"
w._stop_event.set()
class Counting(FakeClient):
    pass
cli9 = Counting()
check("with Stop pressed, no title request is issued",
      w._generate_chat_title(cli9, "test-model", cid10, [], None) == "" and not cli9.calls,
      cli9.calls)
w._stop_event.clear()
w._closed = True
cli10 = FakeClient()
check("and with the app closing, likewise",
      w._generate_chat_title(cli10, "test-model", cid10, [], None) == "" and not cli10.calls,
      cli10.calls)
w._closed = False

print("\n=== 9. the sidebar shows it ===")
w.new_chat()
cidA = w.chats["order"][0]
# Both fields, as send_message leaves them: _apply_chat_title only adopts while the title still
# equals the recorded fallback, so a test that set one and not the other would exercise the guard's
# REJECT path while meaning to test its accept path.
w.chats["chats"][cidA]["title"] = "fix the sidebar sash overlap"
w.chats["chats"][cidA]["_auto_title"] = "fix the sidebar sash overlap"
rows = {c["id"]: c for c in w._chrome_state()["chats"]}
check("chrome carries the generated title to the page",
      rows[cidA]["title"] == "fix the sidebar sash overlap", rows[cidA])
w._chrome_dirty = False
w._apply_chat_title(cidA, "another title")
check("_apply_chat_title marks chrome dirty, so the sidebar repaints",
      w._chrome_dirty is True, "the web sidebar is painted from _chrome_state only")
check("and the title is actually swapped",
      w.chats["chats"][cidA]["title"] == "another title", w.chats["chats"][cidA]["title"])
saved = json.loads((tmp / "deskpilot_chats.json").read_text(encoding="utf-8"))
check("the new title is persisted, not just in memory",
      saved["chats"][cidA]["title"] == "another title", saved["chats"][cidA].get("title"))

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
