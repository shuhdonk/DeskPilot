# -*- coding: utf-8 -*-
r"""Profiles must appear at OPEN, without needing a save first.

THE REPORTED SYMPTOM (measured cause): the page called render() immediately at
script end, but pywebview injects window.pywebview AFTER the document loads. So the
first profiles_list() threw, the catch cached the failure as `state.profiles = []`,
and because [] is TRUTHY in JS the guard `if (!state.profiles)` never retried. The
dropdowns stayed empty for the whole session and only filled in after a save, which
assigned the real list.

This suite reproduces that boot order deliberately: the bridge does NOT exist when
the page script runs, and is injected afterwards. A page that only works when the
bridge is already present fails here - which is the entire point.
"""
import io
import json
import pathlib
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "next"))

import _browser                                              # noqa: E402
import settings_window as sw                                  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


if not _browser.browser_available():
    print("SKIP: no chromium available")
    sys.exit(0)

ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8")
payload = sw.build_payload({"server_url": "http://10.0.4.96:47832/v1",
                            "model_name": "iq3_s"})
html = ui.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))

PROFILES = [
    {"name": "Desktop Strata", "kind": "server",
     "server_url": "http://10.0.4.96:47832/v1", "model_name": "iq3_s",
     "provider_routing": "", "has_key": True},
    {"name": "Old ai-server", "kind": "server",
     "server_url": "http://10.0.4.30:8083/v1", "model_name": "qwen4exp",
     "provider_routing": "", "has_key": True},
    {"name": "DeepSeek fp8", "kind": "openrouter",
     "server_url": "https://openrouter.ai/api/v1",
     "model_name": "deepseek/deepseek-v4.1-flash-1017",
     "provider_routing": "only=deepinfra/fp8, nofallback", "has_key": True},
]

# The bridge is injected AFTER the page has already run its script, exactly like
# pywebview does. Anything that needs the bridge at load time must survive this.
#
# AND the first profiles_list call FAILS. That is the part that actually reproduces
# the bug: without a failure the cache logic never runs, so a suite that only injects
# the bridge late proves nothing (measured - it passed on the broken code). A
# transient first failure is also realistic: it is exactly what happens when the page
# beats the bridge handshake.
LATE = """
window.__dpLate = true;
window.__dpCalls = 0;
window.pywebview = { api: {
  test_connection: async () => ({ok:true, message:"ok"}),
  refresh_models: async () => ({ok:true, ids:[], loaded:[], rows:[],
                                note:"none"}),
  refresh_expert_models: async () => ({ok:true, ids:[]}),
  prompt_get: async () => ({enabled:false, text:"", managed:[]}),
  skills_list: async () => ({ok:true, skills:[]}),
  mcp_list: async () => ({ok:true, servers:[], max:8}),
  save: async () => ({ok:true}), cancel: async () => ({}),
  pick_folder: async () => null, verify_sampling: async () => ({lines:[]}),
  profiles_list: async () => {
    window.__dpCalls += 1;
    if (window.__dpCalls === 1) throw new Error("bridge not ready");
    return {ok:true, profiles:%s, max:40};
  },
  profile_apply: async (n) => ({ok:true, name:n, values:{api_key:"k"}}),
  profile_save: async () => ({ok:true, profiles:%s, message:"saved"}),
  profile_delete: async () => ({ok:true, profiles:[]}),
  parse_snippet: async () => ({ok:true, values:{}, message:"ok"}),
}};
window.dispatchEvent(new Event("pywebviewready"));
""" % (json.dumps(PROFILES), json.dumps(PROFILES))

ASSERT = r"""
return (async () => {
const out = {errors: []};
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
try {
  // The page script has already run with NO bridge present.
  out.bridgeAtStart = !!(window.pywebview && window.pywebview.api);
  // Inject it late, as pywebview does.
  (0, eval)(%s);
  await sleep(600);

  const pick = document.getElementById("prof-pick");
  const orp = document.getElementById("or-pick");
  out.pickOptions = pick ? [...pick.options].map(o => o.textContent.trim()) : [];
  out.orOptions = orp ? [...orp.options].map(o => o.textContent.trim()) : [];
  out.hint = (document.querySelector("#content .conn-hint") || {}).textContent || "";
  out.profilesState = (typeof state !== "undefined") ? state.profiles : "n/a";
  out.calls = window.__dpCalls || 0;
} catch (e) { out.errors.push(String(e && e.stack || e)); }
return out;
})();
""" % json.dumps(LATE)

res = _browser.run_html(html, ASSERT, timeout=180)
errs = [e for e in (res.get("__dpErrors") or []) if "pywebview" not in str(e)]
check("page had no JS errors", not errs, errs[:3])
check("no uncaught errors", not res.get("errors"), res.get("errors", [])[:2])

check("the bridge really was absent when the page script ran",
      res.get("bridgeAtStart") is False, res.get("bridgeAtStart"))

po = res.get("pickOptions", [])
oo = res.get("orOptions", [])
check("server dropdown is populated WITHOUT any save",
      len(po) >= 3, po)
check("both saved servers are listed at open",
      any("Desktop Strata" in t for t in po) and any("Old ai-server" in t for t in po),
      po)
check("OpenRouter dropdown is populated WITHOUT any save",
      any("DeepSeek fp8" in t for t in oo), oo)
check("servers are not mixed into the OpenRouter list",
      not any("Old ai-server" in t for t in oo), oo)
check("OpenRouter profiles are not mixed into the server list",
      not any("DeepSeek fp8" in t for t in po), po)
check("no 'Loading saved connections' left on screen",
      "Loading saved" not in str(res.get("hint")), res.get("hint"))
check("the first fetch really did fail", (res.get("calls") or 0) >= 2,
      res.get("calls"))
# The cache must hold a real list, not the null that meant "retry me".
check("state.profiles holds the loaded list",
      isinstance(res.get("profilesState"), list) and len(res.get("profilesState")) == 3,
      res.get("profilesState"))

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
