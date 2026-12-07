# -*- coding: utf-8 -*-
r"""Agent-team SOW, Batch A: a subagent's limits come from its endpoint, not constants.

THE CLAIMS THIS SUITE EXISTS TO PROTECT:

1. A TASK TOO BIG FOR THE ENDPOINT IS REFUSED BEFORE ANY REQUEST, NAMING BOTH NUMBERS.
   The 2026-12-05 failure was a child grinding for 340 s against a wall nobody told it
   about. A known window that cannot hold the opening prompt must fail instantly.

2. max_tokens IS DERIVED, NOT A FLAT 2000. A reasoning model spent all 2000 on
   reasoning_content and returned empty content. The cap is now what the window has left,
   bounded by AGENT_OUTPUT_CEILING.

3. A TOOL RESULT IS CUT TO THE BUDGET, NOT TO 12000 CHARS. A child on a 262K window can see
   a whole 100 KB file; a child on a small window gets a cut that fits, with a note.

4. THE WINDOW IS DISCOVERED IN LAYERS AND LEARNED FROM A REFUSAL. Manual setting ->
   learned -> /models -> admin probe; an overflow refusal teaches the real number and the
   child retries once with it.

5. A KNOWN WINDOW THAT FILLS STOPS THE CHILD WITH NUMBERS; A GUESSED ONE NEVER DOES.

6. THE ENDPOINT EDITOR STORES A CONTEXT LENGTH THE RESOLVER READS, and refuses nonsense.

Network and model calls are stubbed: every number below is one this suite chose, so a
check cannot pass because some real server on this machine happened to answer.
"""
import io
import json
import pathlib
import sys
import tempfile
import threading
import time
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "next"))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:300]))


import deskpilot as app                                          # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp(prefix="agentA_"))
# These two are fixed at import, beside deskpilot.py: move them or WebApp() writes a chat file there.
app.CHATS_FILE = pathlib.Path(tempfile.mkdtemp(prefix="dpstore_")) / "deskpilot_chats.json"
app.SETTINGS_FILE = app.CHATS_FILE.with_name("deskpilot_settings.json")
app.agent_workspace_root = lambda: tmp / "_agents"
app.BASE_DIR = tmp

# ---- network stubs: the suite decides what every server reports ---------------------
NET = {"models": [], "probe": 0, "fetch_calls": 0, "probe_calls": 0}


def fake_fetch(url, key="", timeout=8, errors=None):
    NET["fetch_calls"] += 1
    return list(NET["models"])


def fake_probe(url, key="", timeout=2.5, want_model=""):
    NET["probe_calls"] += 1
    return {"window": NET["probe"], "loaded_name": "", "source": "/props" if NET["probe"] else ""}


app.fetch_model_info = fake_fetch
app.probe_server_context = fake_probe


def reset_net(models=None, probe=0):
    NET.update(models=list(models or []), probe=probe, fetch_calls=0, probe_calls=0)
    app._AGENT_CTX_CACHE.clear()
    app._AGENT_CTX_LEARNED.clear()


# ============================ 1. discovery layers ============================
print("=== 1. the window is discovered in layers ===")
reset_net(models=[{"id": "m1", "max_model_len": 262144}])
w, s = app.agent_context_window("http://srv/v1", "", "m1", override=40000)
check("a manual endpoint setting wins over /models", (w, s) == (40000, "endpoint setting"), (w, s))
check("and asks the server nothing", NET["fetch_calls"] == 0, NET["fetch_calls"])

w, s = app.agent_context_window("http://srv/v1", "", "m1")
check("/models entry with the exact id is used", (w, s) == (262144, "/models"), (w, s))
w2, _ = app.agent_context_window("http://srv/v1", "", "m1")
check("the result is cached (one fetch for two lookups)", NET["fetch_calls"] == 1 and w2 == 262144,
      NET["fetch_calls"])

reset_net(models=[{"id": "a", "context_length": 999999}, {"id": "b", "context_length": 888888},
                  {"id": "c", "context_length": 777777}], probe=8192)
w, s = app.agent_context_window("http://cat/v1", "", "zzz")
check("an ambiguous catalogue is NOT trusted (no biggest-figure guess)", w != 999999, (w, s))
check("it falls through to the admin probe", (w, s) == (8192, "/props"), (w, s))

reset_net()
w, s = app.agent_context_window("http://silent/v1", "", "m")
check("a server that reports nothing yields UNKNOWN (0), not a made-up number", (w, s) == (0, ""), (w, s))
reset_net()
w, s = app.agent_context_window("", "", "m")
check("no URL yields unknown without touching the network",
      (w, s) == (0, "") and NET["fetch_calls"] == 0, (w, s, NET["fetch_calls"]))

print("\n=== 2. a refusal teaches the real window ===")
reset_net(models=[{"id": "m1", "max_model_len": 262144}])
strata = ("request exceeds the context window: prompt (540052 tokens) leaves no room to "
          "answer in the context (8192); requests are never truncated")
n = app.agent_note_overflow("http://srv/v1", "m1", strata)
check("the WINDOW number is learned, never the prompt size", n == 8192, n)
w, s = app.agent_context_window("http://srv/v1", "", "m1")
check("a learned window outranks /models (it describes the serving process)",
      (w, s) == (8192, "learned from server refusal"), (w, s))
check("an implausible number is not learned",
      app.agent_note_overflow("http://x/v1", "m", "context window is 3 tokens") == 0)
check("learning is per endpoint+model, not global",
      app.agent_context_window("http://other/v1", "", "m1")[0] != 8192)

# ============================ 3. the pure budget helpers ============================
print("\n=== 3. budgets are derived from the window ===")
C = app.AGENT_OUTPUT_CEILING
check("output ceiling is far above the old starving 2000", C >= 8192, C)
check("unknown window -> the ceiling", app.agent_output_budget(0, 5000) == C)
check("big window, small prompt -> the ceiling", app.agent_output_budget(262144, 3000) == C)
ob = app.agent_output_budget(8192, 7000)
check("small window nearly full -> what is left (below the floor)", 0 <= ob < app.AGENT_MIN_OUTPUT, ob)
check("never negative", app.agent_output_budget(8192, 50000) == 0)

big = app.agent_tool_result_budget(262144, 3000)
check("a 262K window allows far more than the old flat 12000-char cut", big > 12000 * 5, big)
check("but never above the per-result ceiling", big <= app.AGENT_TOOL_RESULT_MAX_CHARS, big)
check("a nearly-full window still gets a usable floor",
      app.agent_tool_result_budget(8192, 8000) == app.AGENT_TOOL_RESULT_MIN_CHARS)
check("an unknown window budgets from the documented default, not zero",
      app.agent_tool_result_budget(0, 0) == app.agent_tool_result_budget(app.AGENT_CTX_UNKNOWN_DEFAULT, 0))

r = app.agent_preflight(8192, "/props", 9000, "tiny-model")
check("pre-flight refuses a prompt over the threshold of a KNOWN window", bool(r), r)
check("the refusal names the prompt estimate", "9,000" in r, r)
check("the refusal names the window", "8,192" in r, r)
check("the refusal names the model", "tiny-model" in r, r)
check("and says what to do", "shorten" in r.lower() or "pieces" in r.lower(), r)
check("a GUESSED window never refuses", app.agent_preflight(8192, "", 9000) == "")
check("a prompt that fits is not refused", app.agent_preflight(262144, "/models", 9000) == "")

bb = app.agent_budget_brief(262144, "/models", 40, 150000)
check("the brief states the window", "262,144" in bb, bb[:200])
check("the brief states the step budget", "40 tool steps" in bb, bb[:300])
check("the brief tells it how to read big files", "offset" in bb and "limit" in bb)
check("an unknown window is stated as unknown, not invented",
      "unknown" in app.agent_budget_brief(0, "", 40, 4000).lower())

# ============================ 4. driving the real child loop ============================
print("\n=== 4. the child loop uses the derived limits ===")
import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
web_main.WebApp._get_client = lambda self: types.SimpleNamespace()
web_main.WebApp._client_for = lambda self, u, k: types.SimpleNamespace()
W = web_main.WebApp()
W.settings["file_workspace"] = str(tmp)
W.settings["model_name"] = "m1"
W.settings["context_window_override"] = 0

BIGFILE = tmp / "big.txt"
BIGFILE.write_text(("x" * 99) + "\n" + ("abcdefghij" * 10000) + "TAIL-MARKER-END", encoding="utf-8")

CALLS = []


def scripted(script):
    """_agent_create replacement: records each request, answers from `script` in order."""
    CALLS.clear()
    it = iter(script)

    def fake(client, kw, timeout):
        CALLS.append({"kw": kw, "timeout": timeout})
        try:
            step = next(it)
        except StopIteration:
            return ("FINAL REPORT", [], {"prompt_tokens": 100, "completion_tokens": 5}, "")
        return step(kw)
    app._agent_create = fake


def read_call(cid="r1", path=None, extra=None):
    a = {"path": str(path or BIGFILE)}
    a.update(extra or {})
    return [{"id": cid, "name": "read_local_file", "arguments": json.dumps(a)}]


def tool_msgs(kw):
    return [m for m in kw["messages"] if m.get("role") == "tool"]


# ---- 4a. the SOW's named test: refused before any request, naming both numbers ----
W.settings["server_url"] = "http://tiny/v1"
W.settings["context_window_override"] = 2000
reset_net()
scripted([])
W._delegate_calls_this_turn = 0
W.current_chat_id = None
res = W._run_subagent("Review this.", "B" * 40000, "", "pre1")
check("*** an oversized task is refused before ANY request ***", len(CALLS) == 0, len(CALLS))
check("its state says why", res.get("state") == "too_big", res.get("state"))
check("the note names the window", "2,000" in str(res.get("note")), res.get("note"))
check("the note names the prompt estimate (a number over the window)",
      any(tok.replace(",", "").isdigit() and int(tok.replace(",", "")) > 2000
          for tok in str(res.get("note")).replace("~", " ").split()), res.get("note"))
check("no workspace is left behind for a refused task",
      not (tmp / "_agents" / "pre1").exists())
W.settings["context_window_override"] = 0

# ---- 4b. max_tokens derived; brief carries the budget; big file read whole ----
W.settings["server_url"] = "http://big/v1"
reset_net(models=[{"id": "m1", "max_model_len": 262144}])
scripted([lambda kw: ("", read_call(), {"prompt_tokens": 4000, "completion_tokens": 20}, ""),
          lambda kw: ("done reading", [], {"prompt_tokens": 40000, "completion_tokens": 20}, "")])
res = W._run_subagent("Read big.txt and report its tail.", "", "", "big1")
check("the run finished", res.get("state") == "done", (res.get("state"), res.get("note")))
check("first request max_tokens == the ceiling on a 262K window",
      CALLS and CALLS[0]["kw"].get("max_tokens") == app.AGENT_OUTPUT_CEILING,
      CALLS and CALLS[0]["kw"].get("max_tokens"))
check("requests use the long per-request timeout, not the old 300 s wall",
      CALLS and CALLS[0]["timeout"] == app.AGENT_REQUEST_TIMEOUT_S and
      app.AGENT_REQUEST_TIMEOUT_S > 300, CALLS and CALLS[0]["timeout"])
sysmsg = str(CALLS[0]["kw"]["messages"][0].get("content")) if CALLS else ""
check("the brief tells the child its window", "# Your budget" in sysmsg and "262,144" in sysmsg,
      sysmsg[-400:])
tm = tool_msgs(CALLS[1]["kw"]) if len(CALLS) > 1 else []
body = str(tm[0].get("content")) if tm else ""
check("*** a 100 KB file reaches a 262K-window child whole (old cut was 12000) ***",
      "TAIL-MARKER-END" in body and len(body) > 12000, len(body))

# ---- 4c. small known window: the same read is cut to fit, with a note ----
W.settings["server_url"] = "http://small/v1"
reset_net(models=[{"id": "m1", "n_ctx": 16384}])
# The fake server reports a prompt_tokens a little ABOVE the suite's own estimate, as real
# tokenizers do (estimates under-count). A figure below the estimate would be a fixture that
# contradicts the server it imitates.
scripted([lambda kw: ("", read_call(), {"prompt_tokens": app.agent_estimate_tokens(
                          kw["messages"]) + app.agent_estimate_tokens(kw.get("tools") or []) + 500,
                                         "completion_tokens": 20}, ""),
          lambda kw: ("ok", [], {"prompt_tokens": 12000, "completion_tokens": 20}, "")])
res = W._run_subagent("Read big.txt.", "", "", "small1")
tm = tool_msgs(CALLS[1]["kw"]) if len(CALLS) > 1 else []
body = str(tm[0].get("content")) if tm else ""
check("on a 16K window the result is cut (the tail does not arrive)",
      "TAIL-MARKER-END" not in body, len(body))
check("the cut fits the budget (well under the file size)", 0 < len(body) < 20000, len(body))
mt = CALLS[0]["kw"].get("max_tokens") if CALLS else None
check("max_tokens on a 16K window is below the ceiling and above the floor",
      isinstance(mt, int) and app.AGENT_MIN_OUTPUT <= mt <= app.AGENT_OUTPUT_CEILING, mt)
mt2 = CALLS[1]["kw"].get("max_tokens") if len(CALLS) > 1 else None
check("the SECOND request's budget uses the server's prompt_tokens, so it shrinks",
      isinstance(mt2, int) and isinstance(mt, int) and mt2 < mt, (mt, mt2))

# ---- 4d. a refusal teaches the window; the child retries once and succeeds ----
W.settings["server_url"] = "http://learn/v1"
reset_net()                       # server reports nothing -> guessed window (32768)
scripted([lambda kw: ("", [], None, "request exceeds the available context size (20000), "
                                    "try increasing it"),
          lambda kw: ("REPORT AFTER RETRY", [], {"prompt_tokens": 3000, "completion_tokens": 9}, "")])
res = W._run_subagent("Short task.", "", "", "learn1")
check("the overflow refusal was retried exactly once", len(CALLS) == 2, len(CALLS))
check("and the child then finished", res.get("state") == "done" and "RETRY" in str(res.get("report")),
      (res.get("state"), res.get("note")))
check("the retry's max_tokens fits the learned window and is smaller than the first",
      len(CALLS) == 2 and CALLS[1]["kw"]["max_tokens"] < 20000 and
      CALLS[1]["kw"]["max_tokens"] < CALLS[0]["kw"]["max_tokens"],
      [c["kw"].get("max_tokens") for c in CALLS])
check("the learned window is remembered for later children on that endpoint",
      app.agent_context_window("http://learn/v1", "", "m1") == (20000, "learned from server refusal"))

# ---- 4d'. a learned window too small for the child's own brief + tools: a clear refusal ----
W.settings["server_url"] = "http://learn8k/v1"
reset_net()
scripted([lambda kw: ("", [], None, "request exceeds the available context size (8192), "
                                    "try increasing it")])
res = W._run_subagent("Short task.", "", "", "learn8k")
check("an 8K window that cannot hold the brief + tools is refused, not retried into a wall",
      res.get("state") == "too_big" and len(CALLS) == 1, (res.get("state"), len(CALLS)))
check("in the same words as an up-front refusal (names the window)",
      "8,192" in str(res.get("note")) and "learned from server refusal" in str(res.get("note")),
      res.get("note"))
check("and never says 'after 0 step(s)'", "0 step" not in str(res.get("note")), res.get("note"))

# ---- 4e. a KNOWN window that fills stops the child, with numbers ----
W.settings["server_url"] = "http://full/v1"
reset_net(models=[{"id": "m1", "max_model_len": 12000}])
scripted([lambda kw: ("", read_call(extra={"limit": 100}),
                      {"prompt_tokens": 11500, "completion_tokens": 10}, "")])
res = W._run_subagent("Fill it.", "", "", "full1")
check("a full KNOWN window stops the child", res.get("state") == "context_full",
      (res.get("state"), res.get("note")))
check("after one request, not a server refusal later", len(CALLS) == 1, len(CALLS))
check("the note names the window", "12,000" in str(res.get("note")), res.get("note"))
check("and keeps the diff of work done", isinstance(res.get("diff"), dict), res.get("diff"))

# ---- 4f. a GUESSED window never stops the child on its own ----
W.settings["server_url"] = "http://guess/v1"
reset_net()
scripted([lambda kw: ("", read_call(extra={"limit": 100}),
                      {"prompt_tokens": app.AGENT_CTX_UNKNOWN_DEFAULT + 5000,
                       "completion_tokens": 10}, ""),
          lambda kw: ("GUESS OK", [], {"prompt_tokens": 100, "completion_tokens": 5}, "")])
res = W._run_subagent("Keep going.", "", "", "guess1")
check("past the GUESSED window the child still sends its next request", len(CALLS) == 2, len(CALLS))
check("with the minimum output budget", len(CALLS) == 2 and
      CALLS[1]["kw"]["max_tokens"] == app.AGENT_MIN_OUTPUT,
      [c["kw"].get("max_tokens") for c in CALLS])
check("and finishes", res.get("state") == "done", (res.get("state"), res.get("note")))

# ---- 4g. the parent sees the refusal as a tool error with the numbers ----
W.settings["server_url"] = "http://tiny2/v1"
W.settings["context_window_override"] = 2000
reset_net()
scripted([])
W._delegate_calls_this_turn = 0
W._plan_chat = lambda: {"messages": []}
W._chat_mutate = lambda fn, chat_id=None: True
# Agent-team Batch B: delegate_task returns at once; the refusal is the agent's REPORT, which
# check_agents hands the lead. Same words, delivered one call later.
_ack = W._tool_delegate_task(task="Review.", context="C" * 40000)
import re as _re                                                 # noqa: E402
_ids = _re.findall(r"^- (ag\d+) ", _ack, _re.M)
_end = time.time() + 30
while _ids and time.time() < _end and W._agent_reg()[_ids[0]].state not in app.AGENT_TERMINAL:
    time.sleep(0.02)
out = W._agent_reg()[_ids[0]].report_text if _ids else _ack
check("the parent's tool result is an ERROR it can act on", out.startswith("ERROR") and "2,000" in out,
      out[:300])
check("still no request was made", len(CALLS) == 0, len(CALLS))
W.settings["context_window_override"] = 0

# ============================ 5. settings bridge + UI ============================
print("\n=== 5. the endpoint editor stores what the resolver reads ===")
import settings_window as sw                                     # noqa: E402
H = sw.Api
holder = type("H", (), {})()
holder._settings = {"model_name": "p", "server_url": "http://p/v1", "api_key": "", "endpoints": []}
holder._lock = threading.RLock()
holder._persist = lambda: True
holder._endpoint_rows = lambda: sw.Api._endpoint_rows(holder)

r = H.endpoint_add(holder, "big", "http://b/v1", "", "m", "131,072")
check("a context length is accepted (with a thousands separator)", r.get("ok") is True, r)
check("it is stored as an int", holder._settings["endpoints"][0].get("context_window") == 131072,
      holder._settings["endpoints"][0])
ep = app.resolve_agent_endpoint(holder._settings, "big")
check("the resolver hands it to the child as its override", ep.get("ctx_override") == 131072, ep)
check("and agent_context_window honours it",
      app.agent_context_window(ep["url"], "", ep["model"], ep["ctx_override"]) ==
      (131072, "endpoint setting"))
r = H.endpoint_add(holder, "old", "http://o/v1", "", "m")
check("the old 4-argument call still works (blank = detect)", r.get("ok") is True and
      [e for e in holder._settings["endpoints"] if e["name"] == "old"][0]["context_window"] == 0, r)
for bad in ("abc", "50", "99999999999"):
    r = H.endpoint_add(holder, "bad" + str(len(bad)), "http://x/v1", "", "m", bad)
    check("nonsense context length %r is refused" % bad,
          r.get("ok") is False and "context_window" in r.get("errors", {}), r)
r = H.endpoint_update(holder, "big", "big", "http://b2/v1", "", "m", "131072")
check("an edit keeps the context length", [e for e in holder._settings["endpoints"]
                                          if e["name"] == "big"][0]["context_window"] == 131072)
r = H.endpoint_update(holder, "big", "big", "http://b2/v1", "", "m", "")
check("clearing it on edit goes back to detect", [e for e in holder._settings["endpoints"]
                                                 if e["name"] == "big"][0]["context_window"] == 0)
check("the primary's override comes from Settings -> Connection",
      app.resolve_agent_endpoint({"server_url": "u", "model_name": "m",
                                  "context_window_override": 65536}, "")["ctx_override"] == 65536)
lst = H.endpoints_list(holder)["endpoints"]
check("endpoints_list reports the field to the panel", all("context_window" in e for e in lst), lst)

ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8", errors="replace")
check("the panel has a Context length input", 'id="ep-ctx"' in ui)
check("Add passes it to the bridge", "api.endpoint_add(name, url, key, model, ctx)" in ui)
check("Save changes passes it too",
      "api.endpoint_update(state.epEditing, name, url, key, model, ctx)" in ui)
check("Edit loads the stored value back", '"#ep-ctx").value = row.context_window' in ui)

# ============================ 6. wiring ============================
print("\n=== 6. wiring ===")
import inspect                                                   # noqa: E402
loop = inspect.getsource(app.DeskpilotApp._run_subagent_loop)
check("the flat AGENT_MAX_TOKENS is gone from the code", not hasattr(app, "AGENT_MAX_TOKENS"))
check("the loop derives max_tokens from the window", "agent_output_budget(" in loop)
check("the loop cuts tool results by budget", "agent_tool_result_budget(" in loop)
check("the old flat cut is not used for tool results", "AGENT_MAX_CONTEXT_CHARS" not in loop)
check("the loop learns from overflow refusals", "agent_note_overflow(" in loop)
check("the step budget was raised", app.AGENT_MAX_STEPS >= 24, app.AGENT_MAX_STEPS)
run = inspect.getsource(app.DeskpilotApp._run_subagent)
check("pre-flight runs before the loop is entered",
      "agent_preflight(" in run and run.find("agent_preflight(") < run.find("_run_subagent_loop("))

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
