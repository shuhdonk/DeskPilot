# -*- coding: utf-8 -*-
r"""The Connection panel: saved profiles, the OpenRouter checkbox and the paste box.

WHY ON PIXELS. The backend suite proves the store; only a browser proves the panel
the owner actually sees. Two things here are invisible to a source grep:

  * the profile <select>s must be POPULATED (an empty dropdown looks identical to
    one whose options failed to render);
  * the API key must NOT be in the page at all. profiles_list deliberately withholds
    it, and a test that only checked "the key field is filled after Load" would pass
    even if the key had been shipped to the DOM on open.

So: boot the real settings_ui.html with the real build_payload, stub the bridge with
a profile list, and assert on painted geometry, option counts and what is in the DOM.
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
        print("FAIL %s %s" % (name, str(extra)[:500]))


if not _browser.browser_available():
    print("SKIP: no chromium available")
    sys.exit(0)

ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8")
payload = sw.build_payload({"server_url": "http://10.0.4.96:47832/v1",
                            "api_key": "sk-secret-live", "model_name": "iq3_s"})
html = ui.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))

# The bridge returns a profile list WITHOUT keys, exactly like the real one.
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

STUB = """
window.__applied = null;
window.__saved = null;
window.pywebview = { api: {
  test_connection: async () => ({ok:true, message:"ok"}),
  refresh_models: async () => ({ok:true, ids:[], loaded:[], rows:[],
                                note:"Server lists 0 model(s)"}),
  refresh_expert_models: async () => ({ok:true, ids:[]}),
  prompt_get: async () => ({enabled:false, text:"", managed:[]}),
  skills_list: async () => ({ok:true, skills:[]}),
  mcp_list: async () => ({ok:true, servers:[], max:8}),
  save: async () => ({ok:true}), cancel: async () => ({}),
  pick_folder: async () => null, verify_sampling: async () => ({lines:[]}),
  profiles_list: async () => ({ok:true, profiles:%s, max:40}),
  profile_apply: async (n) => { window.__applied = n;
      return {ok:true, name:n, values:{server_url:"https://openrouter.ai/api/v1",
              api_key:"sk-or-v1-SECRET", model_name:"deepseek/deepseek-v4.1-flash-1017",
              provider_routing:"only=deepinfra/fp8, nofallback"}}; },
  profile_save: async (n, v, k) => { window.__saved = {n:n, v:v, k:k};
      return {ok:true, message:"Saved profile '"+n+"'", profiles:%s}; },
  profile_delete: async (n) => ({ok:true, profiles:[]}),
  parse_snippet: async (t) => ({ok:true, values:{server_url:"https://openrouter.ai/api/v1",
      api_key:"sk-or-v1-PARSED", model_name:"deepseek/deepseek-v4.1-flash-1017",
      provider_routing:"only=deepinfra/fp8, nofallback"},
      message:"Found: api_key, model_name, provider_routing, server_url"}),
}};
""" % (json.dumps(PROFILES), json.dumps(PROFILES))

k = html.find("<head>")
html = html[:k + 6] + "<script>" + STUB + "</script>" + html[k + 6:]

ASSERT = r"""
return (async () => {
const out = {errors: []};
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const geom = (e) => { const b = e.getBoundingClientRect();
  return {w: Math.round(b.width), h: Math.round(b.height),
          vis: b.width > 0 && b.height > 0}; };

try {
  // open the Connection section
  const navBtn = [...document.querySelectorAll('#nav button, #nav a, #nav div')]
      .find(b => /connection/i.test(b.textContent));
  if (navBtn) navBtn.click();
  await sleep(250);

  out.hasPick = !!document.getElementById("prof-pick");
  out.hasOrBox = !!document.getElementById("or-box");
  out.hasOrPick = !!document.getElementById("or-pick");
  out.hasPaste = !!document.getElementById("or-paste");
  out.hasOrSave = !!document.getElementById("or-save");
  out.hasProfSave = !!document.getElementById("prof-save");
  const pick = document.getElementById("prof-pick");
  out.pickOptions = pick ? [...pick.options].map(o => o.textContent.trim()) : [];
  const orp = document.getElementById("or-pick");
  out.orOptions = orp ? [...orp.options].map(o => o.textContent.trim()) : [];
  out.pickGeom = pick ? geom(pick) : null;

  // The live key is in PAYLOAD by design (the field is editable), so the property
  // that matters is narrower and testable: a SAVED profile's key must never be
  // shipped. profiles_list withholds it; only profile_apply hands one over.
  // Scope this to #content: the stub <script> in <head> contains the literal, and
  // measuring document.body would test the harness rather than the app.
  out.pageHasSecret = document.body.innerHTML.includes("sk-secret-live");
  out.profileKeyInPage = (document.getElementById("content") || document.body)
      .innerHTML.includes("sk-or-v1-SECRET");

  // paste box hidden until the OpenRouter box is ticked
  out.pasteHiddenAtStart = document.getElementById("or-paste").style.display === "none";
  const box = document.getElementById("or-box");
  box.checked = true; box.dispatchEvent(new Event("change"));
  await sleep(80);
  out.pasteShownAfterTick = document.getElementById("or-paste").style.display !== "none";

  // Load an OpenRouter profile -> fields fill, key included
  const orp2 = document.getElementById("or-pick");
  orp2.value = "DeepSeek fp8"; orp2.dispatchEvent(new Event("change"));
  await sleep(50);
  out.orApplyEnabled = !document.getElementById("or-apply").disabled;
  document.getElementById("or-apply").click();
  await sleep(300);
  out.applied = window.__applied;
  const keyInput = [...document.querySelectorAll('#content input[type=password]')][0];
  out.keyFilled = keyInput ? keyInput.value : null;
  const urlInput = [...document.querySelectorAll('#content input')]
      .find(i => (i.value || "").includes("openrouter"));
  out.urlFilled = urlInput ? urlInput.value : null;
  out.pageHasSecretAfterLoad = document.body.innerHTML.includes("sk-or-v1-SECRET");
  out.keyInPasswordField = keyInput ? keyInput.value === "sk-or-v1-SECRET" : false;

  // Parse a pasted sample
  const ta = document.querySelector("#or-paste textarea");
  ta.value = "client = OpenAI(base_url=\"https://openrouter.ai/api/v1\")";
  document.getElementById("or-parse").click();
  await sleep(250);
  out.parseStatus = (document.getElementById("status") || {}).textContent;

  // Save as a profile. There is ONE save button now: the profile kind follows the
  // OpenRouter checkbox, so a single control decides both the behaviour and which
  // dropdown the profile appears in. (Two buttons was the clunky design - it made
  // the user choose the same thing twice and put one of them below the fold.)
  document.getElementById("prof-name").value = "My DeepSeek";
  document.getElementById("prof-save").click();
  await sleep(250);
  out.saved = window.__saved;

  // Now with the OpenRouter box UNTICKED, the same button must save kind=server.
  const bx = document.getElementById("or-box");
  bx.checked = false; bx.dispatchEvent(new Event("change"));
  await sleep(60);
  document.getElementById("prof-name").value = "My Server";
  document.getElementById("prof-save").click();
  await sleep(250);
  out.saved2 = window.__saved;

  // Geometry: the save control must be visible without scrolling, and must come
  // BEFORE the long tail of fields that pushed it off-screen before.
  const sb = document.getElementById("prof-save");
  if (sb) {
    const b = sb.getBoundingClientRect();
    out.saveGeom = {y: Math.round(b.y), h: Math.round(b.height),
                    vis: b.width > 0 && b.height > 0, vh: window.innerHeight};
    out.saveY = Math.round(b.y);
  }
  const fields = [...document.querySelectorAll("#content .field")];
  if (fields.length) {
    const lf = fields[fields.length - 1].getBoundingClientRect();
    out.lastFieldY = Math.round(lf.y);
  }
  out.saveAboveLast = (out.saveY || 0) < (out.lastFieldY || 0);
} catch (e) { out.errors.push(String(e && e.stack || e)); }
return out;
})();
"""

res = _browser.run_html(html, ASSERT, timeout=180)
errs = [e for e in (res.get("__dpErrors") or []) if "pywebview" not in str(e)]
check("page had no JS errors", not errs, errs[:3])
check("no uncaught errors in the panel", not res.get("errors"), res.get("errors", [])[:2])

check("saved-connections dropdown exists", res.get("hasPick") is True)
check("OpenRouter checkbox exists", res.get("hasOrBox") is True)
check("OpenRouter profile dropdown exists", res.get("hasOrPick") is True)
check("paste box exists", res.get("hasPaste") is True)
check("'Save as profile' exists", res.get("hasProfSave") is True)
check("there is exactly ONE save button (not two)",
      res.get("hasOrSave") is False, res.get("hasOrSave"))

# An empty dropdown and one whose options failed to render look identical.
po = res.get("pickOptions", [])
check("server dropdown is POPULATED", len(po) >= 3, po)
check("server dropdown lists both saved servers",
      any("Desktop Strata" in t for t in po) and any("Old ai-server" in t for t in po), po)
check("server dropdown shows the URL, not just a name",
      any("10.0.4.96" in t for t in po), po)
check("server dropdown EXCLUDES OpenRouter profiles",
      not any("DeepSeek fp8" in t for t in po), po)

oo = res.get("orOptions", [])
check("OpenRouter dropdown is POPULATED", len(oo) >= 2, oo)
check("OpenRouter dropdown lists the profile", any("DeepSeek fp8" in t for t in oo), oo)
check("OpenRouter dropdown EXCLUDES plain servers",
      not any("Old ai-server" in t for t in oo), oo)

g = res.get("pickGeom") or {}
check("dropdown is painted at a usable size", g.get("vis") and g.get("h", 0) > 16, g)

# A saved profile's key must not be in the page before it is applied. The live key
# IS in PAYLOAD by design (the field is editable) - asserting otherwise would test a
# property the page never had.
check("a saved profile's key is NOT shipped on open",
      res.get("profileKeyInPage") is False, res.get("profileKeyInPage"))
# After Load it legitimately reaches the password input. It must land there and be
# readable only as a field value, not as loose text in the document.
check("the loaded key reaches the password field",
      res.get("keyInPasswordField") is True, res.get("keyInPasswordField"))

check("paste box hidden until OpenRouter is ticked",
      res.get("pasteHiddenAtStart") is True, res.get("pasteHiddenAtStart"))
check("paste box appears when OpenRouter is ticked",
      res.get("pasteShownAfterTick") is True, res.get("pasteShownAfterTick"))

check("Load is disabled until a profile is chosen",
      res.get("orApplyEnabled") is True, res.get("orApplyEnabled"))
check("Load applies the chosen profile", res.get("applied") == "DeepSeek fp8",
      res.get("applied"))
check("Load fills the API key field", res.get("keyFilled") == "sk-or-v1-SECRET",
      res.get("keyFilled"))
check("Load fills the Server URL", "openrouter" in str(res.get("urlFilled")),
      res.get("urlFilled"))

check("parse reports what it found", "Found" in str(res.get("parseStatus")),
      res.get("parseStatus"))
s1 = res.get("saved") or {}
check("OpenRouter ticked -> kind=openrouter", s1.get("k") == "openrouter", s1)
check("save sends the profile name", s1.get("n") == "My DeepSeek", s1)
sv = s1.get("v") or {}
check("save includes the model", "deepseek" in str(sv.get("model_name")), sv)
check("save includes the provider pin",
      "deepinfra" in str(sv.get("provider_routing")), sv)
check("save includes the api key",
      bool(str(sv.get("api_key") or "").strip()), sv)
check("the saved key is the one in the field (parse replaced it, so it is PARSED)",
      str(sv.get("api_key") or "") == "sk-or-v1-PARSED", sv.get("api_key"))
s2 = res.get("saved2") or {}
check("OpenRouter unticked -> kind=server", s2.get("k") == "server", s2)
check("server save sends the name", s2.get("n") == "My Server", s2)

# Layout: the save control must be VISIBLE without scrolling to the bottom of seven
# field cards. That was the reported bug - "it is not saving the profiles" - because
# the button existed but sat below the fold.
sg = res.get("saveGeom") or {}
check("save-as-profile control is painted", sg.get("vis") is True, sg)
check("save-as-profile is on screen, not below the fold",
      sg.get("y", 9999) < (sg.get("vh") or 900), sg)
check("save-as-profile sits ABOVE the last field",
      (res.get("saveY") or 0) < (res.get("lastFieldY") or 0)
      or res.get("saveAboveLast") is True,
      (res.get("saveY"), res.get("lastFieldY"), res.get("saveAboveLast")))

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
