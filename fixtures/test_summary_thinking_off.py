# -*- coding: utf-8 -*-
"""Compaction / handoff summaries must ask for thinking OFF.

THE BUG (owner 2026-11-16, seen live): "📦 Compaction summary was empty - retrying
with a larger completion budget (16384)…"

Neither summary path sent any reasoning control, so the request went out at the
SERVER DEFAULT effort. On a reasoning model, thinking tokens are charged against
max_tokens: the model spends the whole completion budget thinking and returns
content=''. The ladder below that (4096 -> 16384 -> uncapped) therefore treats the
symptom - each rung just buys the thinking more room, so the note keeps appearing
and every attempt costs more time. The app already knew this about its title
request ("a reasoning model given 512 can spend every one of them thinking and
return nothing at all") and disables thinking there; the two summary paths were
missed.

The fake client records the kwargs of EVERY call, because the assertion that
matters is about what was sent, not what came back. Response objects carry exactly
the attributes the code reads: choices[0].message.content / .reasoning_content /
model_extra, and choices[0].finish_reason.

Run:  py -3 test_summary_thinking_off.py
"""
import io
import pathlib
import sys
import threading

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  PASS  %s" % name)
    else:
        fail += 1
        print("  FAIL  %s   %s" % (name, str(extra)[:300]))


import deskpilot as A                                        # noqa: E402


class Msg:
    def __init__(self, content, reasoning=""):
        self.content = content
        self.reasoning_content = reasoning or None
        self.model_extra = {"reasoning_content": reasoning} if reasoning else {}


class Choice:
    def __init__(self, msg, finish="stop"):
        self.message = msg
        self.finish_reason = finish


class Resp:
    def __init__(self, msg, finish="stop"):
        self.choices = [Choice(msg, finish)]


class Client:
    """Records every call. `script` is the list of responses/exceptions to return."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        outer = self

        class C:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        outer.calls.append(dict(kwargs))
                        item = outer.script.pop(0) if outer.script else Resp(Msg("S"))
                        if isinstance(item, Exception):
                            raise item
                        return item

        self.chat = C.chat

    @property
    def extra_bodies(self):
        return [c.get("extra_body") for c in self.calls]

    @property
    def caps(self):
        return [c.get("max_tokens") for c in self.calls]


class Summariser:
    """Fake self for the two summary methods: stubs only what they touch."""
    _closed = False

    def __init__(self, client):
        self.client = client
        self.settings = {"model_name": "m", "server_url": "http://s/v1"}
        self.notes = []
        self.errors = []
        self._stop_event = threading.Event()

    def _get_client(self):
        return self.client

    def _ctx_window(self):
        return 200000

    def _post(self, fn, *a, **k):
        try:
            fn(*a, **k)
        except Exception:
            pass

    def render_note(self, t, *a, **k):
        self.notes.append(t)

    def render_error(self, t, *a, **k):
        self.errors.append(t)

    _generate_compaction_summary = A.DeskpilotApp._generate_compaction_summary
    _handoff_worker = A.DeskpilotApp._handoff_worker


OLD = [{"role": "user", "content": "q%d " % i + "x" * 60} for i in range(8)]
CHAT = {"title": "t", "messages": OLD, "thinking": "Default"}

print("=== 1. the summary request asks for thinking OFF ===")
c = Client([Resp(Msg("TASK - do the thing"))])
s = Summariser(c)
out = s._generate_compaction_summary(OLD, dict(CHAT))
check("summary returned", out.strip() == "TASK - do the thing", out[:80])
check("*** exactly ONE request was needed (no empty-retry ladder fired) ***",
      len(c.calls) == 1, c.calls)
check("*** the request disabled thinking ***",
      c.calls[0].get("extra_body") == {"enable_thinking": False},
      c.calls[0].get("extra_body"))
check("and it still bounded the completion (thinking off is not 'no cap')",
      c.calls[0].get("max_tokens") == A.COMPACTION_SUMMARY_MAX_TOKENS,
      c.calls[0].get("max_tokens"))
check("no 'summary was empty' note was shown",
      not any("empty" in n.lower() for n in s.notes), s.notes)

print("\n=== 2. a server that rejects the extension still gets a summary ===")
c2 = Client([Exception("BadRequestError: Unexpected chat_template_kwargs enable_thinking"),
             Resp(Msg("TASK - recovered"))])
s2 = Summariser(c2)
out2 = s2._generate_compaction_summary(OLD, dict(CHAT))
check("summary still produced", out2.strip() == "TASK - recovered", out2[:80])
check("first attempt sent the extension, second dropped it",
      c2.extra_bodies[0] == {"enable_thinking": False} and len(c2.extra_bodies) > 1
      and c2.extra_bodies[1] is None, c2.extra_bodies)
check("*** the rejection did NOT consume an empty-retry rung (cap unchanged) ***",
      len(set(c2.caps)) == 1, c2.caps)
check("and it did not escalate to 16384",
      A.SUMMARY_RETRY_TOKENS not in c2.caps, c2.caps)

print("\n=== 3. the empty-retry ladder still works (regression guard) ===")
c3 = Client([Resp(Msg("", "lots of hidden reasoning"), "length"),
             Resp(Msg("TASK - after retry"))])
s3 = Summariser(c3)
out3 = s3._generate_compaction_summary(OLD, dict(CHAT))
check("recovered on the retry", out3.strip() == "TASK - after retry", out3[:80])
check("the ladder still escalates when content really is empty",
      c3.caps[0] == A.COMPACTION_SUMMARY_MAX_TOKENS and c3.caps[1] == A.SUMMARY_RETRY_TOKENS,
      c3.caps)
check("every attempt keeps thinking off",
      all(b == {"enable_thinking": False} for b in c3.extra_bodies), c3.extra_bodies)

print("\n=== 4. ladder exhausted -> reasoning is salvaged, not lost ===")
c4 = Client([Resp(Msg("", "R" * 500), "length"), Resp(Msg("", "R" * 500), "length"),
             Resp(Msg("", "R" * 500), "length")])
s4 = Summariser(c4)
out4 = s4._generate_compaction_summary(OLD, dict(CHAT))
check("the thinking text is carried over instead of a digest",
      out4.startswith("R" * 50), out4[:60])

print("\n=== 5. the handoff path got the same fix ===")
c5 = Client([Resp(Msg("## Handoff\nTASK - carry on"))])
s5 = Summariser(c5)
s5.chats = {"chats": {"c1": dict(CHAT)}, "order": ["c1"]}
s5._handoff_worker("c1", dict(CHAT), 190000)
hb = [x.get("extra_body") for x in c5.calls]
check("*** the handoff summary request disabled thinking too ***",
      bool(hb) and hb[0] == {"enable_thinking": False}, hb)

c6 = Client([Exception("400: reasoning_effort not supported here"),
             Resp(Msg("## Handoff\nTASK - recovered"))])
s6 = Summariser(c6)
s6.chats = {"chats": {"c1": dict(CHAT)}, "order": ["c1"]}
s6._handoff_worker("c1", dict(CHAT), 190000)
hb6 = [x.get("extra_body") for x in c6.calls]
check("handoff drops the extension on rejection and still summarises",
      len(hb6) > 1 and hb6[0] == {"enable_thinking": False} and hb6[1] is None, hb6)

print("\n=== 6. the source really says it (not just a lucky fake) ===")
src = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
for fn in ("_generate_compaction_summary", "_handoff_worker"):
    k = src.find("def " + fn)
    j = src.find("\n    def ", k + 10)
    body = src[k:j]
    check("%s sends enable_thinking False" % fn,
          'kwargs["extra_body"] = {"enable_thinking": False}' in body, body[:120])
    check("  and is gated so a rejecting server is survivable",
          "thinking_off_ok" in body and "chat_template_kwargs" in body)
    # Anchored on the loop STATEMENT, not the word: the compaction docstring contains "while"
    # ("...while the digest grew and nested itself"), so a bare find() matched prose 3100 chars
    # before the flag and failed on correct code.
    check("  and the flag lives OUTSIDE the rebuild loop",
          -1 < body.find("thinking_off_ok = True") < body.find("\n        while "),
          (body.find("thinking_off_ok = True"), body.find("\n        while ")))

print("\nSUMMARY THINKING %s  %d passed, %d failed"
      % ("OK" if fail == 0 else "FAIL", ok, fail))
sys.exit(1 if fail else 0)
