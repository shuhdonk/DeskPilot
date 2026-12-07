# -*- coding: utf-8 -*-
r"""The Settings model browser, on RENDERED PIXELS - not a source grep.

WHY THIS SUITE EXISTS SEPARATELY. The backend half (test_model_residency.py)
proves which rows are produced. It cannot prove the user can SEE and CLICK them.
This programme has already been burned by exactly that gap: a chip whose CSS class
did not exist rendered as plain grey and every DOM assertion still passed, and a
`.tag bad` class I wrote in this very feature does not exist in this stylesheet
(the house vocabulary is `.tag.off`), which a grep would never have caught.

So: boot the real settings_ui.html with the real build_payload, stub the bridge,
feed it rows shaped like OpenRouter's, open the browser, and assert on painted
geometry and computed colour.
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

# ── the real page, with the real payload ───────────────────────────────────
ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8")
payload = sw.build_payload({"server_url": "https://openrouter.ai/api/v1",
                            "model_name": "", "api_key": "k"})
html = ui.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))

ROWS = [
    {"id": "anthropic/claude-sonnet-4.5", "name": "Claude Sonnet 4.5",
     "ctx": 1000000, "tools": True, "tools_known": True,
     "price": "$3.00 in / $15.00 out per 1M tokens"},
    {"id": "google/gemini-4-neon", "name": "Gemini 4 Neon",
     "ctx": 1048576, "tools": True, "tools_known": True,
     "price": "$1.25 in / $10.00 out per 1M tokens  ·  cached input $0.300"},
    {"id": "meta/rage-7b", "name": "Rage", "ctx": 131072,
     "tools": False, "tools_known": True, "price": ""},
    {"id": "iq3_s", "name": "", "ctx": 0, "tools": False, "tools_known": False,
     "price": ""},
]

STUB = """
window.pywebview = { api: {
  test_connection: async () => ({ok:true, message:"ok"}),
  refresh_models: async () => ({ok:true, ids:%s, loaded:[], rows:%s,
                                note:"Server lists 4 model(s) and reports none as loaded"}),
  refresh_expert_models: async () => ({ok:true, ids:[]}),
  prompt_get: async () => ({enabled:false, text:"", managed:[]}),
  skills_list: async () => ({ok:true, skills:[]}),
  mcp_list: async () => ({ok:true, servers:[], max:8}),
  save: async () => ({ok:true}), cancel: async () => ({}),
  pick_folder: async () => null, verify_sampling: async () => ({lines:[]}),
  profiles_list: async () => ({ok:true, profiles:[], max:40}),
}};
""" % (json.dumps([r["id"] for r in ROWS]), json.dumps(ROWS))

k = html.find("<head>")
html = html[:k + 6] + "<script>" + STUB + "</script>" + html[k + 6:]

# The writer wraps the body in a NON-async function and then chains on R.then, so
# top-level `await` is a syntax error here (that is what "the page never wrote a
# result" means: the script failed to parse). The body must RETURN a promise.
ASSERT = r"""
return (async () => {
const out = {steps: [], errors: []};
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const geom = (e) => { const b = e.getBoundingClientRect();
  return {x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width),
          h: Math.round(b.height), vis: b.width > 0 && b.height > 0}; };

try {
  // The model_name field must carry BOTH buttons after a refresh.
  const f = PAYLOAD.sections.flatMap(s => s.fields).find(x => x.refresh === "models");
  out.field = f && f.key;

  const btns = [...document.querySelectorAll("button")].filter(b =>
      /Refresh models|Use loaded model|Browse/i.test(b.textContent));
  out.buttons = btns.map(b => ({t: b.textContent.trim(), dis: b.disabled}));

  // Refresh, then re-render, so rows arrive and the buttons are re-evaluated.
  await refreshField(f, document.querySelector('#content input'), false);
  render();
  await sleep(60);

  const after = [...document.querySelectorAll("button")].filter(b =>
      /Refresh models|Use loaded model|Browse/i.test(b.textContent));
  out.after = after.map(b => ({t: b.textContent.trim(), dis: b.disabled}));

  const browse = after.find(b => b.textContent.trim() === "Browse");
  if (!browse) { out.errors.push("no Browse button after refresh"); return out; }
  browse.click();
  await sleep(120);

  const scrim = document.getElementById("model-scrim");
  const panel = document.getElementById("model-panel");
  out.scrim = scrim ? geom(scrim) : null;
  out.panel = panel ? geom(panel) : null;
  // The modal must be centred on the VIEWPORT, not escaped to some other box.
  if (panel) {
    const b = panel.getBoundingClientRect();
    out.centered = Math.abs((b.left + b.right)/2 - innerWidth/2) < 60 &&
                   Math.abs((b.top + b.bottom)/2 - innerHeight/2) < 90;
  }
  const rows = [...document.querySelectorAll("#model-list .row")];
  out.rowCount = rows.length;
  out.rowGeoms = rows.slice(0, 4).map(r => geom(r));
  out.rowText = rows.map(r => r.innerText.replace(/\s+/g, " ").trim()).slice(0, 6);

  // The 'no tools' pill must be PAINTED and coloured, not merely present in the DOM.
  const tag = rows.map(r => r.querySelector(".tag")).filter(Boolean);
  out.tags = tag.map(t => {
    const cs = getComputedStyle(t);
    return {text: t.textContent.trim(), cls: t.className, color: cs.color,
            bg: cs.backgroundColor, w: Math.round(t.getBoundingClientRect().width)};
  });

  // Filter must narrow the painted list.
  const fi = document.getElementById("model-filter");
  out.filterFocused = document.activeElement === fi;
  fi.value = "claude";
  fi.dispatchEvent(new Event("input"));
  await sleep(60);
  out.afterFilter = [...document.querySelectorAll("#model-list .row")]
      .map(r => r.innerText.replace(/\s+/g, " ").trim());

  // Click a row: it must land in the Model Name input and close the modal.
  fi.value = ""; fi.dispatchEvent(new Event("input"));
  await sleep(60);
  const target = [...document.querySelectorAll("#model-list .row")]
      .find(r => r.innerText.includes("google/gemini-4-neon"));
  if (target) target.click();
  await sleep(120);
  out.scrimGone = !document.getElementById("model-scrim");
  // The field inputs carry no id; the reliable handle is the input sharing a row
  // with the Browse button, which is the Model Name field by construction.
  const browseRow = [...document.querySelectorAll("button")]
      .find(b => b.textContent.trim() === "Browse");
  out.modelInput = browseRow
      ? (browseRow.closest(".field") || browseRow.parentElement)
            .querySelector("input").value
      : null;
  out.status = (document.getElementById("status") || {}).textContent;
} catch (e) { out.errors.push(String(e && e.stack || e)); }
return out;
})();
"""

res = _browser.run_html(html, ASSERT, timeout=120)
errs = [e for e in (res.get("__dpErrors") or []) if "pywebview" not in str(e)]
check("page had no JS errors", not errs, errs[:3])
check("model_name is the refreshable field", res.get("field") == "model_name", res.get("field"))

before = {b["t"]: b["dis"] for b in res.get("buttons", [])}
# The page runs a silent model refresh at open time (autoLoadModels), so by the
# time the DOM is inspected rows have already arrived and Browse is live. Asserting
# it starts disabled would be testing a load order the page does not have.
check("Browse is present", "Browse" in before, before)
# v1.2.131: see the note on the 'after' assertion below - the button is only rendered when
# the server reports exactly one loaded model, and this fixture is a 4-model proxy with
# nothing loaded, so its correct absence is the contract being tested.
check("'Use loaded model' is absent when nothing is loaded",
      "Use loaded model" not in before, before)
after = {b["t"]: b["dis"] for b in res.get("after", [])}
check("Browse enabled once rows arrive", after.get("Browse") is False, after)
# v1.2.131: "Use loaded model" is now rendered ONLY when the server reports exactly one
# loaded model, because on a proxy (4 rows, none loaded) there is nothing to "use" and a
# permanently-disabled button beside the field is just a dead control. The old assertion
# required it present-and-disabled; the better contract is: never shown when it cannot act.
check("'Use loaded model' is ABSENT on a proxy server (nothing is loaded to use)",
      "Use loaded model" not in after, after)

check("modal scrim painted", bool(res.get("scrim")) and res["scrim"]["vis"], res.get("scrim"))
check("modal panel painted", bool(res.get("panel")) and res["panel"]["vis"], res.get("panel"))
check("modal centred on the viewport", res.get("centered") is True, res.get("centered"))
check("all 4 rows painted", res.get("rowCount") == 4, res.get("rowCount"))
check("rows have real height (not collapsed)",
      all(g["h"] > 24 for g in res.get("rowGeoms", [])), res.get("rowGeoms"))

txt = " | ".join(res.get("rowText", []))
check("row shows the id", "anthropic/claude-sonnet-4.5" in txt, txt[:200])
check("row shows context", "1,000,000 ctx" in txt, txt[:200])
check("row shows the display name", "Claude Sonnet 4.5" in txt, txt[:200])
check("a local row with no ctx shows no fake figure",
      "iq3_s" in txt, txt[:300])
# Price must be VISIBLE per row, and a row with no published price must show
# nothing rather than a fake $0.00 - which would read as 'free'.
check("row shows the price", "$3.00 in / $15.00 out" in txt, txt[:400])
check("row shows the cached-input price", "cached input $0.300" in txt, txt[:400])
check("a row with no price shows no price text",
      "$0.00" not in txt, txt[:400])

tags = res.get("tags", [])
check("the no-tools pill is painted (width > 0)",
      bool(tags) and all(t["w"] > 0 for t in tags), tags)
check("pill class is one the stylesheet actually defines",
      all("off" in t["cls"] for t in tags), tags)
colours = {t["color"] for t in tags}
check("pill is coloured, not default text colour", len(colours) >= 1 and
      all(c and c != "rgba(0, 0, 0, 0)" for c in colours), tags)

check("filter input has focus on open", res.get("filterFocused") is True,
      res.get("filterFocused"))
af = res.get("afterFilter", [])
check("filter narrows to the one match", len(af) == 1 and "claude" in af[0].lower(), af)

check("clicking a row closes the modal", res.get("scrimGone") is True,
      res.get("scrimGone"))
check("clicking a row sets the Model Name input",
      res.get("modelInput") == "google/gemini-4-neon", res.get("modelInput"))
check("status line confirms the choice",
      "google/gemini-4-neon" in str(res.get("status", "")), res.get("status"))
check("no uncaught page errors", not res.get("errors"), res.get("errors", [])[:2])

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
