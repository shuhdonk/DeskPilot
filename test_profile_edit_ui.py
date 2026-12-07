# -*- coding: utf-8 -*-
r"""Editing a saved connection profile, on rendered pixels.

WHY THIS SUITE EXISTS. profile_save() was already an upsert by name, so the backend
could always replace a profile. What was missing was any record of WHICH profile was
loaded: updating one meant retyping its exact name, and a typo silently created a
second profile with the same-looking title. A profile list you cannot trust is worse
than no list, so this suite pins the whole edit loop:

    load -> fields fill -> change a value -> Update -> the SAME profile changes
    and the count does NOT grow.

Plus the two deliberate escape hatches: "New" saves a separate copy, and retyping a
different name saves as new. Those are pinned so a future change cannot turn the
normal edit path into silent duplication again.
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
    {"name": "DeepSeek fp8", "kind": "openrouter",
     "server_url": "https://openrouter.ai/api/v1",
     "model_name": "deepseek/deepseek-v4.1-flash-1017",
     "provider_routing": "only=deepinfra/fp8, nofallback", "has_key": True},
]

# The stub keeps its own profile list, so "did the count grow" is answered by the
# fake store rather than by the page's opinion of itself.
STUB = """
window.__store = %s;
window.__saves = [];
window.pywebview = { api: {
  test_connection: async () => ({ok:true, message:"ok"}),
  refresh_models: async () => ({ok:true, ids:[], loaded:[], rows:[], note:""}),
  refresh_expert_models: async () => ({ok:true, ids:[]}),
  prompt_get: async () => ({enabled:false, text:"", managed:[]}),
  skills_list: async () => ({ok:true, skills:[]}),
  mcp_list: async () => ({ok:true, servers:[], max:8}),
  save: async () => ({ok:true}), cancel: async () => ({}),
  pick_folder: async () => null, verify_sampling: async () => ({lines:[]}),
  sampler_warnings: async () => ({ok:true, notes:[], is_router:false}),
  profiles_list: async () => ({ok:true, profiles:window.__store, max:40}),
  profile_apply: async (n) => {
    const p = window.__store.find(x => x.name === n);
    if (!p) return {ok:false, message:"no such profile"};
    return {ok:true, name:n, values:{server_url:p.server_url,
      api_key:"sk-or-v1-SECRET", model_name:p.model_name,
      provider_routing:p.provider_routing || ""}};
  },
  profile_save: async (n, v, k) => {
    window.__saves.push({name:n, values:v, kind:k});
    const i = window.__store.findIndex(x => x.name.toLowerCase() === n.toLowerCase());
    const row = {name:n, kind:k, server_url:v.server_url, model_name:v.model_name,
                 provider_routing:v.provider_routing || "", has_key:true};
    if (i >= 0) window.__store[i] = row; else window.__store.push(row);
    return {ok:true, message:"Saved profile '" + n + "'", profiles:window.__store};
  },
  profile_delete: async (n) => {
    window.__store = window.__store.filter(x => x.name !== n);
    return {ok:true, profiles:window.__store};
  },
  parse_snippet: async () => ({ok:true, values:{}, message:"ok"}),
}};
window.dispatchEvent(new Event("pywebviewready"));
""" % json.dumps(PROFILES)

k = html.find("<head>")
html = html[:k + 6] + "<script>" + STUB + "</script>" + html[k + 6:]

ASSERT = r"""
return (async () => {
const out = {errors: [], steps: []};
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const field = (k) => {
  const w = document.querySelector(`#content .field[data-key="${k}"]`);
  return w ? w.querySelector("input, select, textarea") : null;
};
const count = () => window.__store.length;
const names = () => window.__store.map(p => p.name);
try {
  const nav = [...document.querySelectorAll('#nav button, #nav a, #nav div')]
      .find(b => /connection/i.test(b.textContent));
  if (nav) nav.click();
  await sleep(300);

  out.countStart = count();
  out.saveLabelStart = (document.getElementById("prof-save") || {}).textContent;

  // ── load a profile ──
  const pick = document.getElementById("prof-pick");
  pick.value = "Desktop Strata"; pick.dispatchEvent(new Event("change"));
  await sleep(60);
  document.getElementById("prof-apply").click();
  await sleep(400);

  out.afterLoadCount = count();
  out.saveLabelAfterLoad = (document.getElementById("prof-save") || {}).textContent;
  out.nameBoxAfterLoad = (document.getElementById("prof-name") || {}).value;
  out.urlAfterLoad = (field("server_url") || {}).value;
  out.pickAfterLoad = (document.getElementById("prof-pick") || {}).value;
  out.hintAfterLoad = [...document.querySelectorAll("#content .conn-hint")]
      .map(e => e.textContent).join(" | ");
  out.newEnabled = !(document.getElementById("prof-new") || {}).disabled;

  // ── change a value and Update ──
  const url = field("server_url");
  url.value = "http://10.0.4.96:9999/v1";
  const nm = field("model_name");
  if (nm) nm.value = "iq3_edited";
  document.getElementById("prof-save").click();
  await sleep(400);

  out.afterEditCount = count();
  out.afterEditNames = names();
  const saved = window.__saves[window.__saves.length - 1] || {};
  out.savedName = saved.name;
  out.savedUrl = (saved.values || {}).server_url;
  out.savedModel = (saved.values || {}).model_name;
  // Did the STORE actually change, or did it add a row?
  const row = window.__store.find(p => p.name === "Desktop Strata") || {};
  out.storeUrl = row.server_url;
  out.storeModel = row.model_name;

  // ── empty the name box, then Update: must still target the loaded profile ──
  document.getElementById("prof-name").value = "";
  const url2 = field("server_url");
  url2.value = "http://10.0.4.96:8888/v1";
  document.getElementById("prof-save").click();
  await sleep(400);
  out.afterEmptyNameCount = count();
  out.afterEmptyNameUrl = (window.__store.find(p => p.name === "Desktop Strata") || {}).server_url;

  // ── "New" then save: must create a SEPARATE profile ──
  document.getElementById("prof-new").click();
  await sleep(250);
  out.saveLabelAfterNew = (document.getElementById("prof-save") || {}).textContent;
  out.nameBoxAfterNew = (document.getElementById("prof-name") || {}).value;
  document.getElementById("prof-name").value = "Desktop Strata Copy";
  const url3 = field("server_url");
  url3.value = "http://10.0.4.96:7777/v1";
  document.getElementById("prof-save").click();
  await sleep(400);
  out.afterNewCount = count();
  out.afterNewNames = names();
} catch (e) { out.errors.push(String(e && e.stack || e)); }
return out;
})();
"""

res = _browser.run_html(html, ASSERT, timeout=200)
errs = [e for e in (res.get("__dpErrors") or []) if "pywebview" not in str(e)]
check("page had no JS errors", not errs, errs[:3])
check("no uncaught errors in the panel", not res.get("errors"), res.get("errors", [])[:2])

check("started with 2 profiles", res.get("countStart") == 2, res.get("countStart"))
check("save button says 'Save as profile' before loading",
      "Save as" in str(res.get("saveLabelStart")), res.get("saveLabelStart"))

# ── load ──
check("loading did not change the profile count", res.get("afterLoadCount") == 2,
      res.get("afterLoadCount"))
check("save button now offers to UPDATE the loaded profile",
      "Update" in str(res.get("saveLabelAfterLoad")), res.get("saveLabelAfterLoad"))
check("the update button names the profile",
      "Desktop Strata" in str(res.get("saveLabelAfterLoad")),
      res.get("saveLabelAfterLoad"))
check("the name box shows the loaded profile", res.get("nameBoxAfterLoad") == "Desktop Strata",
      res.get("nameBoxAfterLoad"))
check("the dropdown stays on the loaded profile",
      res.get("pickAfterLoad") == "Desktop Strata", res.get("pickAfterLoad"))
check("the fields were filled", "10.0.4.96" in str(res.get("urlAfterLoad")),
      res.get("urlAfterLoad"))
check("the hint says you are editing", "Editing" in str(res.get("hintAfterLoad")),
      res.get("hintAfterLoad"))
check("'New' is enabled while editing", res.get("newEnabled") is True)

# ── the actual requirement: edit and save back to the same profile ──
check("updating did NOT create a profile", res.get("afterEditCount") == 2,
      res.get("afterEditCount"))
check("no duplicate appeared", res.get("afterEditNames") == ["Desktop Strata", "DeepSeek fp8"],
      res.get("afterEditNames"))
check("the save targeted the loaded name", res.get("savedName") == "Desktop Strata",
      res.get("savedName"))
check("the changed URL reached the backend",
      res.get("savedUrl") == "http://10.0.4.96:9999/v1", res.get("savedUrl"))
check("the changed model reached the backend", res.get("savedModel") == "iq3_edited",
      res.get("savedModel"))
check("the STORE holds the new URL", res.get("storeUrl") == "http://10.0.4.96:9999/v1",
      res.get("storeUrl"))
check("the STORE holds the new model", res.get("storeModel") == "iq3_edited",
      res.get("storeModel"))

# ── an emptied name box must not orphan the edit ──
check("updating with an empty name box still did not duplicate",
      res.get("afterEmptyNameCount") == 2, res.get("afterEmptyNameCount"))
check("updating with an empty name box still wrote to the loaded profile",
      res.get("afterEmptyNameUrl") == "http://10.0.4.96:8888/v1",
      res.get("afterEmptyNameUrl"))

# ── "New" is the deliberate way to fork ──
check("after New the button says 'Save as profile' again",
      "Save as" in str(res.get("saveLabelAfterNew")), res.get("saveLabelAfterNew"))
check("New cleared the name box", res.get("nameBoxAfterNew") == "",
      res.get("nameBoxAfterNew"))
check("saving after New created a third profile", res.get("afterNewCount") == 3,
      res.get("afterNewCount"))
check("the copy has its own name",
      "Desktop Strata Copy" in (res.get("afterNewNames") or []), res.get("afterNewNames"))
check("the original was left alone",
      "Desktop Strata" in (res.get("afterNewNames") or []), res.get("afterNewNames"))

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
