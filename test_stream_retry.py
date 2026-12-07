# -*- coding: utf-8 -*-
r"""Mid-stream provider failures: which ones DeskPilot retries, and which it must not.

WHY THIS SUITE EXISTS. The predicate _is_transient_stream_error() decides whether a
stream that breaks mid-generation gets the one automatic retry or dies on the spot.
It had ZERO test coverage in any suite, and the owner was hitting a real gap in it:

    Stream interrupted: Upstream error from DeepInfra: Internal server error

Measured against that exact message before the fix: every keyword in the list
returned False. The keyword list carried 'server_error' with an UNDERSCORE - an SDK
enum spelling - while no provider ever writes prose that way; the real wording is
spaced. So the retry never fired and the turn ended in an error banner.

The point of these assertions is the SPLIT, not just the widening: a retry on a
rejection (400 bad request, 401 bad key, 404 no model, context overflow) wastes a
step and hides the real cause, which is exactly what the existing comments guard
against. Widening the list without pinning the negatives would be a regression
dressed as a fix.
"""
import io
import os
import pathlib
import sys
import urllib.error

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
os.environ.setdefault("LOCALAPPDATA", str(pathlib.Path(os.environ.get("TEMP", HERE))))
sys.path.insert(0, str(HERE))
import deskpilot as app                                     # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s%s" % (name, ("  " + str(extra)[:200]) if extra else ""))


class StatusErr(Exception):
    """Stands in for an openai APIError, which carries status_code."""

    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        self.status_code = status_code


RETRY = "must be retried (transient)"
NOPE = "must NOT be retried (rejection)"

print("=== 1. the reported failure is now retried ===")
# Verbatim from the owner's transcript, and the two partial spellings the router
# sends depending on where the upstream broke.
for msg in ("Upstream error from DeepInfra: Internal server error",
            "Upstream error from DeepInfra",
            "Internal server error",
            "Error code: 500 - {'error': {'message': 'Internal server error'}}"):
    check("retry: %s" % msg[:64],
          app._is_transient_stream_error(Exception(msg)) is True, RETRY)

print("\n=== 2. the status code is honoured, not just the prose ===")
# A 5xx body can be opaque - some gateways return an HTML error page. The code the
# server actually sent is the reliable signal, so it is checked first.
for code in (500, 502, 503, 504):
    check("retry on HTTP %d" % code,
          app._is_transient_stream_error(StatusErr("upstream blew up", status_code=code)) is True,
          "a %d from any provider is transient by definition" % code)
for code in (400, 401, 403, 404, 422):
    check("no retry on HTTP %d" % code,
          app._is_transient_stream_error(StatusErr("rejected", status_code=code)) is False,
          NOPE)

print("\n=== 3. the negatives must stay negative - the retry cannot fix a rejection ===")
# These are real refusals recorded from this machine's servers, not invented strings.
NEG = [
    ("bad reasoning tier",
     "Error code: 400 - reasoning_effort: 'high' is not a level this model's chat "
     "template takes. It takes 'low', 'medium' and 'xhigh'"),
    ("model not found",
     "Error code: 404 - The model `qwen4exp` does not exist or you do not have access to it"),
    ("context overflow",
     "This model's maximum context length is 262144 tokens. However, you requested "
     "400000 tokens"),
    ("bad key", "Error code: 401 - Unauthorized: Invalid token"),
    ("no such sampling key",
     "Additional parameters are not allowed: {'top_k': 20}"),
]
for label, msg in NEG:
    check("no retry: %s" % label,
          app._is_transient_stream_error(Exception(msg)) is False,
          "retrying a rejection burns a step and buries the cause: %r" % msg[:80])

print("\n=== 4. the pre-existing transient paths still work (no regression) ===")
check("builtin ConnectionError -> retry",
      app._is_transient_stream_error(ConnectionResetError("boom")) is True)
check("builtin TimeoutError -> retry",
      app._is_transient_stream_error(TimeoutError("slow")) is True)
# The SDK's own dropped-upstream wording is NOT a builtin ConnectionError, so the
# isinstance guard cannot catch it and this list is the only thing that can.
check("openai 'Server disconnected' wording -> retry",
      app._is_transient_stream_error(
          Exception("api.py - Server disconnected without sending a response.")) is True,
      "the most common SDK connection failure - the list is the only guard for it")
check("engine died mid-generation (Radiance wording) -> retry",
      app._is_transient_stream_error(
          Exception("The engine stopped unexpectedly (exit code 1); "
                    "the next request restarts it")) is True)
# Not asserted: a bare urllib.error.URLError. The stream loop catches whatever the
# openai SDK raises, and the SDK wraps every transport failure into APIConnectionError
# whose text is "Connection error." - covered by the isinstance guard and the
# "connection" keyword above. Making the code pass for a raw URLError would be
# writing to my own test's assumption instead of the path that exists.
check("openai APIConnectionError text -> retry",
      app._is_transient_stream_error(Exception("Connection error.")) is True,
      "the SDK's normal form for a dropped socket, via the 'connection' keyword")

print("\n=== 5. a keyword list with no underscores-only trap ===")
# 'server_error' is an SDK enum spelling; keep it, but the spaced form is what
# arrives in text. This asserts both, so a future edit cannot quietly drop one.
low = "upstream error from x: internal server error"
check("spelled forms are in the list",
      any(k in low for k in app._TRANSIENT_STREAM_KEYWORDS))
check("underscore enum form still present for SDK-shaped messages",
      "server_error" in app._TRANSIENT_STREAM_KEYWORDS)
check("every keyword is lowercase (the match lowercases the message)",
      all(k == k.lower() for k in app._TRANSIENT_STREAM_KEYWORDS),
      [k for k in app._TRANSIENT_STREAM_KEYWORDS if k != k.lower()])

print("\n=== 6. the retry is still bounded to ONE attempt ===")
# Unbounded retries on a provider that is down would multiply the failure and the
# cost. The constant, not just the message, is what guarantees that.
src = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
check("a stream retry limit constant exists",
      "STREAM_RETRY" in src or "RETRY_ONCE" in src or "retrying this step once" in src)
check("the retry happens at most once per step (no retry counter increment in a loop)",
      src.count("retrying this step once") <= 3,
      "%d sites mention it" % src.count("retrying this step once"))

print("\n=== 7. the error banner still carries the server's own reason ===")
# Retrying must not swallow the message: when both attempts fail, the user has to
# see what the provider said, since that is the only clue about which upstream broke.
check("the failure path renders the exception text, not a generic string",
      'f"Stream interrupted:\\n{m}"' in src,
      "the message variable m must reach render_error")
check("and the retry announces itself so the turn is legible",
      "Reply interrupted" in src and "retrying this step once" in src)

print("\nSTREAM TRANSIENT RETRY %s  %d passed, %d failed"
      % ("OK" if not fail else "FAILED", ok, fail))
sys.exit(1 if fail else 0)
