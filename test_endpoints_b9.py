# -*- coding: utf-8 -*-
r"""v1.2.125: named model endpoints for subagents.

THE CLAIM THIS SUITE EXISTS TO PROTECT, in order of cost:

1. A BLANK endpoint changes nothing. Every existing delegate_task call - and every
   existing test - must behave exactly as before. Section 2 asserts the resolver
   returns the primary for "" and for None.

2. A MISCONFIGURED endpoint never pretends to be a second opinion. This is the whole
   point of the feature: two reviewers on two models catch what one model cannot, but
   only if they really are two models. A silent fallback would give the parent the same
   model twice while it believed it had independent review - the worst outcome
   available. Section 4 asserts the fallback is REPORTED, not hidden.

3. An UNKNOWN name fails fast and cheaply. Section 3 asserts it costs no turn slot and
   says what IS configured, so the parent can correct itself in one step.

4. The child's model comes from the ENDPOINT, not from settings["model_name"].
   Section 5 drives _run_subagent against a stub client and asserts the model string
   that actually reached the API call was the endpoint's.
"""
import io
import json
import os
import pathlib
import sys
import tempfile
import types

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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b9_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402
# Workspaces (and agent transcripts beneath them) go to this run's temp folder, never the real
# _agents/ beside the source - this suite used to leave ~20 copies there per run (found in Batch F).
app.agent_workspace_root = lambda: tmp / "_agents"

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "primary-model",
             "api_key": "pk", "temperature": 0.7})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

WS = tmp / "ws"
WS.mkdir(exist_ok=True)
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

# ------------------------------------------------------------------ 1. the setting
print("=== 1. the endpoints setting exists and defaults empty ===")
check("DEFAULT_SETTINGS has 'endpoints'", "endpoints" in app.DEFAULT_SETTINGS)
check("and it defaults to an empty list", app.DEFAULT_SETTINGS["endpoints"] == [])

EPS = [
    {"name": "local", "server_url": "http://127.0.0.1:11434/v1",
     "api_key": "lk", "model": "gemma3"},
    {"name": "remote", "server_url": "https://api.example.com/v1",
     "api_key": "rk", "model": "big-model"},
    # deliberately half-configured: has a name and url but NO model
    {"name": "broken", "server_url": "http://127.0.0.1:1234/v1",
     "api_key": "bk", "model": ""},
]
S = {"server_url": "http://127.0.0.1:9/v1", "api_key": "pk",
     "model_name": "primary-model", "endpoints": EPS}

# ------------------------------------------------- 2. blank = primary, unchanged
print("\n=== 2. blank endpoint means the primary, exactly as before ===")
for label, val in (("empty string", ""), ("None", None), ("whitespace", "   ")):
    r = app.resolve_agent_endpoint(S, val)
    check("blank (%s) -> primary url" % label, r["url"] == "http://127.0.0.1:9/v1")
    check("blank (%s) -> primary model" % label, r["model"] == "primary-model")
    check("blank (%s) -> primary key" % label, r["key"] == "pk")
    check("blank (%s) -> no fallback flag" % label, r["fallback"] == "")
    check("blank (%s) -> named 'primary'" % label, r["name"] == "primary")

# ------------------------------------------------------------ 3. a named endpoint
print("\n=== 3. a configured endpoint resolves to its own url/key/model ===")
r = app.resolve_agent_endpoint(S, "local")
check("url is the endpoint's", r["url"] == "http://127.0.0.1:11434/v1")
check("key is the endpoint's", r["key"] == "lk")
check("model is the endpoint's, NOT the primary's", r["model"] == "gemma3")
check("name is the endpoint's", r["name"] == "local")
check("no fallback", r["fallback"] == "")
r2 = app.resolve_agent_endpoint(S, "remote")
check("second endpoint resolves independently", r2["model"] == "big-model")

# ------------------------------------------- 4. misconfigured / unknown -> reported
print("\n=== 4. an unusable endpoint falls back AND says so ===")
r = app.resolve_agent_endpoint(S, "broken")
check("half-configured endpoint falls back to primary url",
      r["url"] == "http://127.0.0.1:9/v1")
check("and REPORTS the fallback by name", r["fallback"] == "broken")
check("and still returns a usable model", r["model"] == "primary-model")

r = app.resolve_agent_endpoint(S, "does-not-exist")
check("unknown name falls back to primary", r["url"] == "http://127.0.0.1:9/v1")
check("and reports it", r["fallback"] == "does-not-exist")

r = app.resolve_agent_endpoint({"server_url": "u", "api_key": "k",
                                "model_name": "m"}, "local")
check("no endpoints configured at all -> primary", r["url"] == "u")
check("and reports the unmet request", r["fallback"] == "local")

# the setting may be corrupt (hand-edited JSON, an old file) - must not raise
r = app.resolve_agent_endpoint({"server_url": "u", "model_name": "m",
                                "endpoints": "not-a-list"}, "local")
check("a corrupt endpoints value does not raise", r["url"] == "u")
check("and is treated as unconfigured", r["fallback"] == "local")

# --------------------------------------------------------- 5. endpoint_names list
print("\n=== 5. endpoint_names reports only USABLE endpoints ===")
names = app.endpoint_names(S)
check("usable names listed", names == ["local", "remote"], names)
check("half-configured name excluded (it cannot serve a child)", "broken" not in names)
check("empty settings -> no names", app.endpoint_names({}) == [])
check("None settings -> no names", app.endpoint_names(None) == [])

# ------------------------------- 6. the child's model reaches the API call as ours
print("\n=== 6. _run_subagent sends the ENDPOINT's model, not the primary's ===")
import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
w.settings["endpoints"] = EPS

seen = {}


def fake_client(url, key):
    seen["url"], seen["key"] = url, key
    return types.SimpleNamespace()


w._client_for = fake_client
w._get_client = lambda: types.SimpleNamespace()


def fake_agent_create(client, kw, timeout):
    seen["model"] = kw.get("model")
    # No tool calls -> the child is done, and this text is the report.
    return ("REPORT-OK", [], None, None)


app._agent_create = fake_agent_create

res = w._run_subagent("do a thing", "", "local")
check("child completed", res.get("state") == "done", res.get("note"))
check("model sent was the endpoint's", seen.get("model") == "gemma3", seen.get("model"))
check("client built from the endpoint's url",
      seen.get("url") == "http://127.0.0.1:11434/v1", seen.get("url"))
check("result reports which endpoint ran", res.get("endpoint") == "local")
check("result reports no fallback", res.get("fallback") == "")

seen.clear()
res = w._run_subagent("do a thing", "", "")
check("blank endpoint still uses the primary model",
      seen.get("model") == "primary-model", seen.get("model"))
check("blank endpoint reports 'primary'", res.get("endpoint") == "primary")

seen.clear()
res = w._run_subagent("do a thing", "", "broken")
check("misconfigured endpoint ran on the primary model",
      seen.get("model") == "primary-model", seen.get("model"))
check("and the RESULT carries the fallback so the caller can warn",
      res.get("fallback") == "broken", res.get("fallback"))

# ---------------------------------------- 7. the tool refuses an unknown name fast
print("\n=== 7. delegate_task refuses an unknown endpoint without spending a turn ===")
api = web_main.Api(w)
cid = "c1"
w.chats["chats"][cid] = {"title": "t", "messages": [{"role": "user", "content": "go"}],
                         "created": 0, "updated": 0}
w.chats["order"].append(cid)
w.active_chat_id = cid

before = getattr(w, "_agent_calls_turn", 0)
out = w._tool_delegate_task("do a thing", "", "nope-not-real")
check("unknown endpoint returns an ERROR", out.startswith("ERROR:"), out[:120])
check("the error names what IS available", "local" in out, out[:160])
check("no turn slot was consumed",
      getattr(w, "_agent_calls_turn", 0) == before,
      getattr(w, "_agent_calls_turn", 0))

out = w._tool_delegate_task("do a thing", "", "")
check("blank endpoint is NOT refused (it is the default)", "nope" not in out[:40])

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
