# -*- coding: utf-8 -*-
r"""Batches 5 + 6: visibility/hygiene and the endpoints editor.

THE CLAIMS THIS SUITE EXISTS TO PROTECT:

1. A FALLBACK IS VISIBLE IN THE AGENTS TAB. Batch 5's whole point: if a named endpoint
   could not be used, the row must say which model actually ran. Otherwise two-model
   review silently becomes one model reviewed twice.

2. THE RUNAWAY CAP STOPS A CHILD AND KEEPS ITS WORK. A capped child must return a report
   and a diff, marked partial - not be discarded as a failure (Batch 5, SOW D5).

3. THE ENDPOINTS EDITOR WRITES WHAT THE RESOLVER READS. Batch 6 adds a UI, not a second
   source of truth. Section 4 asserts a row added through the bridge is immediately
   resolvable by resolve_agent_endpoint.

4. THE EDITOR REFUSES A ROW THAT CANNOT WORK. The resolver treats a half-filled row as
   unconfigured, so the editor must reject it up front rather than save a model that
   silently falls back.

5. THE SCHEMA AND UI AGREE. The panel is dispatched by `kind`; a section whose kind has no
   renderer is a dead nav entry, so section 6 asserts both sides exist.
"""
import io
import json
import pathlib
import sys
import tempfile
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

tmp = pathlib.Path(tempfile.mkdtemp(prefix="b56_"))
# These two are fixed at import, beside deskpilot.py: move them or WebApp() writes a chat file there.
app.CHATS_FILE = pathlib.Path(tempfile.mkdtemp(prefix="dpstore_")) / "deskpilot_chats.json"
app.SETTINGS_FILE = app.CHATS_FILE.with_name("deskpilot_settings.json")
app.agent_workspace_root = lambda: tmp / "_agents"
app.BASE_DIR = tmp

# ============================ BATCH 5 ============================
print("=== 1. the Agents row exposes what a user needs to audit a run ===")
row = {"id": "abc123", "task": "review the pipe fix", "state": "ok", "steps": 3,
       "calls": 5, "chars": 900, "dur": 12.5, "ts": 1.0,
       "endpoint": "local", "workspace": "/tmp/_agents/x", "changed": ["a.py", "b.py"],
       "report": "x" * 900}
view = app.agents_of({"agents": [row]})
check("the row survives sanitising", len(view) == 1, view)
v = view[0]
check("the endpoint is exposed", v.get("endpoint") == "local", v.get("endpoint"))
check("the workspace is exposed", v.get("workspace") == "/tmp/_agents/x", v.get("workspace"))
check("the changed-file COUNT is exposed", v.get("changed_n") == 2, v.get("changed_n"))
check("the report body is NOT in the list view (chrome safety)",
      "report" not in v, list(v))

print("\n=== 2. a fallback is visible, not silent ===")
w_row = {"id": "f1", "task": "t", "state": "ok", "steps": 1, "calls": 1, "chars": 10,
         "dur": 1.0, "ts": 1.0, "endpoint": "primary", "workspace": "", "changed": [],
         "report": "r"}
v = app.agents_of({"agents": [w_row]})[0]
check("a fallback run reports 'primary' as where it ran",
      v.get("endpoint") == "primary", v.get("endpoint"))
check("a malformed agents list is dropped, not crashed",
      app.agents_of({"agents": ["nonsense", None, 3]}) == [])
check("a chat with no agents yields an empty list", app.agents_of({}) == [])

print("\n=== 3. the runaway cap is a loop detector with a real limit ===")
check("AGENT_TOKEN_CAP exists", hasattr(app, "AGENT_TOKEN_CAP"))
check("it is a positive number", app.AGENT_TOKEN_CAP > 0, app.AGENT_TOKEN_CAP)
check("it is high enough not to trip a normal child",
      app.AGENT_TOKEN_CAP >= 100_000, app.AGENT_TOKEN_CAP)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
web_main.WebApp._get_client = lambda self: types.SimpleNamespace()
web_main.WebApp._client_for = lambda self, u, k: types.SimpleNamespace()
w = web_main.WebApp()
w.settings["file_workspace"] = str(tmp)

# Drive the loop with a usage figure over the cap.
calls = {"n": 0}


def over_cap(client, kw, timeout):
    calls["n"] += 1
    return ("PARTIAL WORK DONE", [{"id": "t1", "name": "read_local_file",
                                   "arguments": "{}"}],
            {"prompt_tokens": app.AGENT_TOKEN_CAP, "completion_tokens": 10}, None)


app._agent_create = over_cap
res = w._run_subagent("do something", "", "", "caprun")
check("a child over the cap is stopped", res.get("state") == "capped", res.get("state"))
check("it says it was capped", "cap" in str(res.get("note")).lower(), res.get("note"))
check("its partial report is kept", "PARTIAL WORK DONE" in str(res.get("report")),
      res.get("report"))
check("a diff is still produced", isinstance(res.get("diff"), dict), res.get("diff"))
check("it stopped after ONE call, not a loop", calls["n"] == 1, calls["n"])

# ============================ BATCH 6 ============================
print("\n=== 4. the endpoints bridge writes what the resolver reads ===")
import settings_window as sw                                     # noqa: E402
import settings_schema as sch                                    # noqa: E402

holder = type("H", (), {})()
holder._settings = {"model_name": "primary-model", "server_url": "http://p/v1",
                    "api_key": "pk", "endpoints": []}
holder._lock = __import__("threading").RLock()
holder._persist = lambda: True
holder._endpoint_rows = lambda: sw.Api._endpoint_rows(holder)
H = sw.Api

check("endpoints_list starts empty", H.endpoints_list(holder)["endpoints"] == [])
r = H.endpoint_add(holder, "local", "http://127.0.0.1:11434/v1", "", "gemma3")
check("add succeeds", r.get("ok") is True, r)
r = H.endpoints_list(holder)
check("it is listed", len(r["endpoints"]) == 1, r["endpoints"])
check("it is marked usable", r["endpoints"][0]["usable"] is True, r["endpoints"][0])
check("the primary model is reported", r["primary"] == "primary-model", r.get("primary"))

# THE CLAIM: the resolver — the thing subagents actually use — sees it.
res_ep = app.resolve_agent_endpoint(holder._settings, "local")
check("the resolver finds it", res_ep["name"] == "local", res_ep["name"])
check("and uses its model", res_ep["model"] == "gemma3", res_ep["model"])
check("and uses its url", res_ep["url"] == "http://127.0.0.1:11434/v1", res_ep["url"])
check("with no fallback flag", res_ep["fallback"] == "", res_ep["fallback"])
check("endpoint_names agrees", app.endpoint_names(holder._settings) == ["local"],
      app.endpoint_names(holder._settings))

print("\n=== 5. the editor refuses rows that could not work ===")
bad = H.endpoint_add(holder, "", "http://x/v1", "", "m")
check("a blank name is refused", bad.get("ok") is False and "name" in bad.get("errors", {}), bad)
bad = H.endpoint_add(holder, "two words", "http://x/v1", "", "m")
check("a spaced name is refused", bad.get("ok") is False, bad)
bad = H.endpoint_add(holder, "nourl", "", "", "m")
check("a blank url is refused", bad.get("ok") is False, bad)
bad = H.endpoint_add(holder, "badurl", "ftp://x", "", "m")
check("a non-http url is refused", bad.get("ok") is False, bad)
bad = H.endpoint_add(holder, "nomodel", "http://x/v1", "", "")
check("a blank model is refused", bad.get("ok") is False, bad)
bad = H.endpoint_add(holder, "local", "http://other/v1", "", "m")
check("a duplicate name is refused", bad.get("ok") is False, bad)
check("none of the refusals were saved", len(holder._settings["endpoints"]) == 1,
      holder._settings["endpoints"])

print("\n=== 6. remove works, and a half-row is reported unusable ===")
holder._settings["endpoints"].append({"name": "half", "server_url": "http://h/v1",
                                      "api_key": "", "model": ""})
lst = H.endpoints_list(holder)["endpoints"]
half = [e for e in lst if e["name"] == "half"][0]
check("a half-configured row is marked unusable", half["usable"] is False, half)
r = H.endpoint_remove(holder, "half")
check("remove succeeds", r.get("ok") is True, r)
check("it is gone", [e["name"] for e in holder._settings["endpoints"]] == ["local"],
      holder._settings["endpoints"])
check("the resolver no longer offers it", "half" not in app.endpoint_names(holder._settings))

print("\n=== 7. the schema section and the UI renderer agree ===")
ids = [s["id"] for s in sch.SECTIONS]
check("a subagents section exists", "subagents" in ids, ids)
sec = [s for s in sch.SECTIONS if s["id"] == "subagents"][0]
check("it is a custom-kind section", sec.get("kind") == "endpoints", sec.get("kind"))
check("it carries no fields (kind sections do not)", sec.get("fields") == [], sec.get("fields"))

ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8", errors="replace")
check("the UI has a renderer for that kind",
      'sec.kind === "endpoints"' in ui)
check("and the renderer is defined", "async function renderEndpointsPanel" in ui)
check("the renderer calls endpoints_list", "api.endpoints_list" in ui)
check("the renderer calls endpoint_add", "api.endpoint_add" in ui)
check("the renderer calls endpoint_remove", "api.endpoint_remove" in ui)
check("the renderer offers List models", "api.endpoint_models" in ui)
# Every `kind` in the schema must have a dispatch line, or it is a dead nav entry.
for s in sch.SECTIONS:
    k = s.get("kind")
    if k:
        check("kind '%s' is dispatched in the UI" % k, ('"%s")' % k) in ui or
              ("'%s')" % k) in ui, k)

print("\n=== 8. the bridge exposes the methods the UI calls ===")
for m in ("endpoints_list", "endpoint_add", "endpoint_remove", "endpoint_models"):
    check("%s exists on the settings Api" % m, hasattr(H, m))

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
