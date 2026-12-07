# -*- coding: utf-8 -*-
r"""Firecrawl scraper: the endpoint DeskPilot actually posts to, and how it reads the reply.

WHY THIS SUITE EXISTS. Firecrawl v1 shuts down 2026-12-10 15:00 UTC; every /v1
request after that returns HTTP 410. DeskPilot has exactly ONE firecrawl call site
(_tool_firecrawl_scrape), and it was on /v1. The old Tk suite for this area asserted
a SOURCE STRING ("https://api.firecrawl.dev/v1/scrape" in src) - a pinned literal
that is both stale-by-design and blind: it says nothing about whether the reply is
parsed correctly, and it fails a legitimate upgrade. So this suite drives the real
function against a stubbed transport and asserts the OUTBOUND URL and the parsing.

Measured against the live API on 2026-11-25 (not assumed): v2/scrape accepts
DeskPilot's exact v1 body - {"url":..., "formats":["markdown"]} - and returns the
same envelope: {"success": true, "data": {"markdown", "metadata"}}. Error bodies
also match what the handler expects: {"error": "Unauthorized: Invalid token"},
HTTP 401. And the documented "Firecrawl refuses reddit.com" behaviour still holds
in v2 (HTTP 403, empty markdown), so the prompt guidance needs no change.
"""
import io
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

TMP = tempfile.mkdtemp(prefix="fcv2_")
os.environ["LOCALAPPDATA"] = TMP
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import deskpilot as app                                    # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s%s" % (name, ("  " + str(extra)[:180]) if extra else ""))


def make_app():
    a = object.__new__(app.DeskpilotApp)
    a.settings = dict(app.DEFAULT_SETTINGS)
    a.settings["firecrawl_api_key"] = "fc-test-key-not-secret"
    a._closed = False
    return a


class Resp:
    """Stand-in for the object urlopen returns in a `with` block."""

    def __init__(self, status, payload):
        self.status = status
        self._b = json.dumps(payload).encode("utf-8") if isinstance(payload, (dict, list)) else payload

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Transport:
    """Captures the request, replays a canned reply. No network in this suite."""

    def __init__(self, reply=None, raises=None):
        self.calls = []
        self.reply = reply
        self.raises = raises

    def __call__(self, req, timeout=None):
        body = req.data.decode("utf-8") if req.data else ""
        self.calls.append({"url": req.full_url,
                           "method": req.get_method(),
                           "auth": req.get_header("Authorization"),
                           "ctype": req.get_header("Content-type"),
                           "body": body})
        if self.raises is not None:
            raise self.raises
        return Resp(self.reply[0], self.reply[1])


def drive(reply=None, raises=None):
    """Run the REAL handler through a stubbed urlopen; return (result, captured)."""
    a = make_app()
    t = Transport(reply, raises)
    real = urllib.request.urlopen
    urllib.request.urlopen = t
    try:
        out = a._tool_firecrawl_scrape("https://example.com/some/page")
    finally:
        urllib.request.urlopen = real
    return out, t.calls[0] if t.calls else None


print("=== 1. the endpoint: v2, and not v1 ===")
out, call = drive(reply=(200, {"success": True,
                               "data": {"markdown": "Hello **world**",
                                        "metadata": {"title": "Example Domain"}}}))
check("posts to /v2/scrape",
      call and call["url"] == "https://api.firecrawl.dev/v2/scrape",
      call and call["url"])
check("no /v1 anywhere in the request", call and "/v1" not in call["url"], call and call["url"])
check("it is a POST", call and call["method"] == "POST", call and call["method"])
check("sends a JSON content-type", call and (call["ctype"] or "").startswith("application/json"),
      call and call["ctype"])
check("sends the Bearer key", call and (call["auth"] or "").startswith("Bearer fc-test-key"),
      call and call["auth"])
body = json.loads(call["body"]) if call and call["body"] else {}
check("the v1 body shape still works on v2 (url + formats)",
      body.get("url") == "https://example.com/some/page" and body.get("formats") == ["markdown"],
      body)
check("the URL is forwarded verbatim", body.get("url") == "https://example.com/some/page", body)

print("\n=== 2. the v2 reply is parsed into the same output as v1 was ===")
check("returns the page markdown", "Hello **world**" in out, out[:120])
check("names the source, so the model knows where it came from",
      out.startswith("Content from https://example.com/some/page (via Firecrawl):"), out[:120])
check("does not claim Firecrawl is not configured", "not configured" not in out, out[:120])

# The 6000-char cap is what keeps a scrape inside the context window; it predates
# v2 and must survive the move.
long_md = "x" * 9000
out, _ = drive(reply=(200, {"success": True,
                           "data": {"markdown": long_md, "metadata": {}}}))
check("a long scrape is truncated, not dumped whole",
      len(out) < 7000 and "truncated" in out and "9000 chars total" in out,
      "len=%d" % len(out))

print("\n=== 3. the failure paths the handler must keep reading correctly ===")
# An empty data object is falsy, so it lands in the error branch with the server's
# own reason (here: none supplied -> "unknown error"). Asserting the real wording,
# not an invented one: an assertion written from a guess is a false alarm generator.
out, _ = drive(reply=(200, {"success": True, "data": {}}))
check("empty data is reported as a failure, never as empty success",
      out.startswith("ERROR:") and "unknown error" in out, out[:160])
out, _ = drive(reply=(200, {"success": True, "data": {"markdown": "   \n  "}}))
check("blank markdown says so plainly",
      "no readable text content was found" in out and not out.startswith("ERROR"), out[:160])
out, _ = drive(reply=(200, {"success": True, "data": None}))
check("data:null does not raise", isinstance(out, str) and out.strip(), out[:140])

# v2 keeps the server's reason in the top-level 'error' key (verified live), and the
# 401 branch is matched by STATUS, so a renamed field could not break it.
err401 = urllib.error.HTTPError("https://api.firecrawl.dev/v2/scrape", 401,
                                "Unauthorized", {},
                                io.BytesIO(b'{"error":"Unauthorized: Invalid token","success":false}'))
out, _ = drive(raises=err401)
check("401 is called out as a key problem, not a network problem",
      "rejected the API key" in out and "HTTP 401" in out, out[:200])
check("401 points at the Settings field that fixes it",
      "Firecrawl API Key" in out and "Settings" in out, out[:200])

# 410 is the exact status Firecrawl returns after v1 retires on 2026-12-10. If a
# source were left on /v1, this is the reply - so the reason must reach the user.
out, _ = drive(raises=urllib.error.HTTPError("https://api.firecrawl.dev/v2/scrape", 410,
                                             "Gone", {},
                                             io.BytesIO(b'{"error":"v1 is retired"}')))
check("a 410 surfaces the server's reason, never an empty success",
      "410" in out and "v1 is retired" in out and out.startswith("ERROR"), out[:200])

# A non-JSON error body: the handler's json.loads fails and it deliberately falls
# back to the status alone rather than pasting garbage. Asserted as-is so a future
# change to that fallback is visible.
out, _ = drive(raises=urllib.error.HTTPError("https://api.firecrawl.dev/v2/scrape", 500,
                                             "boom", {}, io.BytesIO(b"not json at all")))
check("a non-JSON error body still reports the status",
      out.startswith("ERROR") and "HTTP 500" in out, out[:200])

# A transport-level failure must not be laundered into a success string.
out, _ = drive(raises=urllib.error.URLError("no route to host"))
check("a network failure is reported as such",
      isinstance(out, str) and out.startswith("ERROR") and "Could not reach" in out,
      out[:200])

print("\n=== 4. the missing-key guard still short-circuits before any request ===")
a = make_app()
a.settings["firecrawl_api_key"] = ""
real = urllib.request.urlopen
sent = []
urllib.request.urlopen = lambda req, timeout=None: sent.append(req.full_url) or Resp(200, {})
try:
    out = a._tool_firecrawl_scrape("https://example.com")
finally:
    urllib.request.urlopen = real
check("no request is made without a key", sent == [], sent)
check("and it names the field that fixes it",
      "Firecrawl API Key" in out and "Settings" in out, out[:160])

print("\n=== 5. the empty-url guard ===")
a = make_app()
check("empty url never reaches the API",
      a._tool_firecrawl_scrape("").startswith("ERROR"), a._tool_firecrawl_scrape("")[:120])

print("\n=== 6. the source under test points at v2, not the retired v1 ===")
# Only the LOCAL copy is guaranteed to exist. The control harness runs this suite from
# a temp copy of deskpilot_web/, where the sibling trees (deskpilot_data/, Git/) are
# not present - asserting on them would make the suite go RED for a reason that has
# nothing to do with the mutation, and a control that is red before and after proves
# nothing. The cross-tree check is verified separately, once, by _scratch/_fc_ship.py.
local = os.path.join(HERE, "deskpilot.py")
txt = open(local, encoding="utf-8", errors="replace").read()
check("no v1 firecrawl endpoint in the module under test",
      "api.firecrawl.dev/v1" not in txt,
      "%d v1 reference(s)" % txt.count("api.firecrawl.dev/v1"))
check("v2 endpoint present in the module under test",
      "api.firecrawl.dev/v2/scrape" in txt)
for rel in (os.path.join(HERE, "..", "deskpilot_data", "deskpilot.py"),
            os.path.join(HERE, "..", "Git", "DeskPilot", "deskpilot.py")):
    p = os.path.abspath(rel)
    if not os.path.exists(p):
        print("SKIP %s is not alongside this copy" % os.path.relpath(p, HERE))
        continue
    t2 = open(p, encoding="utf-8", errors="replace").read()
    check("no v1 firecrawl endpoint in %s" % os.path.relpath(p, HERE),
          "api.firecrawl.dev/v1" not in t2,
          "%d v1 reference(s)" % t2.count("api.firecrawl.dev/v1"))

print("\n=== 7. the prompts that describe Firecrawl stay true ===")
# 'Firecrawl REFUSES reddit.com outright' was verified against live v2 on 2026-11-25:
# HTTP 403 "we do not support this site", empty markdown. So this guidance is still
# correct and must not be edited away.
_src = open(os.path.join(HERE, "deskpilot.py"), encoding="utf-8", errors="replace").read()
check("the refusal guidance is still in the prompt",
      "Firecrawl REFUSES reddit.com outright" in _src)
check("no prompt or comment still names the retired v1 endpoint",
      "api.firecrawl.dev/v1" not in _src,
      "%d stale v1 reference(s) remain" % _src.count("api.firecrawl.dev/v1"))

print("\nFIRECRAWL V2 %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
sys.exit(1 if fail else 0)
