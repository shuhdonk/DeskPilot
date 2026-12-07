"""v1.2.148: which model an agent runs on, the Agents tab's cards, and reviewers that return nothing.

1. Auto: the main AI picks "main" or "consultant" per job. Main and Consultant, fixed by the user in
   Settings -> Team, win. The consultant comes from its own settings: no Subagents entry needed.
2. The model is offline, at the start or mid-job: one retry, then the agent carries on with the main
   model, and the report, the main AI and the card all say so. A follow-up tries the model again.
3. A reviewer's empty answer: asked once more, then FAILED. A failed review never reads "clean".
4. PROGRESS.md is not the agent's work; the card counts what is still to apply.
5. The pages: the Team model menu, and one card per agent at work with the rest under Finished.
"""
import io
import json
import os
import pathlib
import re
import shutil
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
        print("FAIL %s %s" % (name, str(extra)[:500]))


REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
tmp = pathlib.Path(tempfile.mkdtemp(prefix="agM_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

NS = types.SimpleNamespace
URL = "http://127.0.0.1:9/v1"
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": URL, "model_name": "m", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")
app.probe_server_context = lambda *a, **k: 0
app.AGENT_STREAM = False
AGROOT = tmp / "_agents"
app.agent_workspace_root = lambda: AGROOT
WS = tmp / "ws"
PROJ = WS / "proj"
PROJ.mkdir(parents=True)
(PROJ / "a.txt").write_text("one\n", encoding="utf-8")
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
import settings_schema as ss                                     # noqa: E402
import settings_window as sw                                     # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agent_autowake": False, "agent_notify": False,
                   "agent_review": False, "expert_server_url": "http://cons/v1",
                   "expert_api_key": "k", "expert_model": "big"})
w.settings.setdefault("tool_permissions", {}).update(
    {"write_local_file": "always", "edit_local_file": "always"})
app._sync_active_file_workspace(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()


def resp(text="", tool_calls=None):
    return NS(choices=[NS(message=NS(content=text, tool_calls=tool_calls or [],
                                     reasoning_content=None), delta=None)], usage=None)


def tool(name, **args):
    return resp("", [NS(id="t%d" % time.time_ns(), type="function",
                        function=NS(name=name, arguments=json.dumps(args)))])


class Client:
    """A server whose next answers are scripted: text, a response, or an exception to raise."""
    def __init__(self):
        self.calls, self.script = [], []
        self.chat = NS(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        x = self.script.pop(0) if self.script else "done."
        if isinstance(x, Exception):
            raise x
        return x if isinstance(x, NS) else resp(x)


MAIN, CONS = Client(), Client()
w._get_client = lambda: MAIN
w._client_for = lambda url, key: CONS if "cons" in url else MAIN
w.chats["chats"]["c1"] = {"title": "t", "messages": [{"role": "user", "content": "go"}],
                          "created": 0, "updated": 0}
w.chats["order"].append("c1")
w.current_chat_id = w._run_chat_id = "c1"
w._run_project = ""
w._run_temperature = None
app.AGENT_OFFLINE_RETRY_S = 0.01
DOWN = ConnectionError("connection refused")


def settle(j):
    end = time.time() + 40
    while time.time() < end and j.state != "idle":
        time.sleep(0.02)
    return j.state == "idle"


def hire(task, cons=(), main=(), **kw):
    """Fresh team, scripted servers, one agent: (job, answer), finished."""
    for j in list(w._agent_reg().values()):
        w._agent_retire(j, "test")
    MAIN.calls[:], CONS.calls[:] = [], []
    MAIN.script[:], CONS.script[:] = list(main), list(cons)
    w._delegate_calls_this_turn = 0
    kw.setdefault("mode", "read")
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    if not ids:
        return None, ack
    settle(w._agent_reg()[ids[0]])
    return w._agent_reg()[ids[0]], ack


def ran():
    return [len(CONS.calls), len(MAIN.calls)]


def row(j):
    return next(r for r in w._panel_agents(w.chats["chats"]["c1"]) if r["id"] == j.uid)


# ══ 1. Auto, Main, Consultant ════════════════════════════════════════════════════════════════
print("=== 1. the model choice ===")
TL = list(app.TOOL_SCHEMAS.values())
d = next(s["function"]["description"] for s in app.with_team_roles(TL, w.settings)
         if s["function"]["name"] == "delegate_task")
check("*** the main AI is told the models it can pick, with no Subagents entry ***",
      "MODELS for `endpoint`: main (m), consultant (big)." in d, d[-400:])
check("no consultant, no roles: nothing is added", app.with_team_roles(TL, {"expert_model": "big"}) is TL)
j, a = hire("AUTO")
check("Auto, nothing passed: the main model", ran() == [0, 1], (ran(), a))
j, a = hire("AUTO", endpoint="consultant", title="Check  the login code")
check("*** Auto: the main AI picks the consultant ***",
      ran() == [1, 0] and CONS.calls[0]["model"] == "big" and j.endpoint == "consultant", (ran(), a))
check("the card has the main AI's title", row(j)["title"] == "Check the login code" and
      row(j)["fell"] == "", row(j))
j, a = hire("First line here\nmore detail")
check("no title: the task's first line", row(j)["title"] == "First line here", row(j))
j, a = hire("X", endpoint="nowhere")
check("an unknown model is refused, naming the choices", j is None and "consultant" in a and
      ran() == [0, 0], a)
w.settings["agent_team"] = {"Julie": {"role": "reviewer", "endpoint": "consultant"},
                            "Shawn": {"role": "tester", "endpoint": "main"}}
j, a = hire("X", name="Julie", endpoint="main")
check("*** fixed to Consultant: wins over the main AI's choice, and it is told ***",
      ran() == [1, 0] and "not main: the user fixed Julie's model" in a, (ran(), a))
check("the card has the role", row(j)["role"] == "reviewer", row(j))
j, a = hire("X", name="Shawn", endpoint="consultant")
check("*** fixed to Main: wins too ***", ran() == [0, 1], (ran(), a))
w.settings["agent_team"] = {"Julie": {"endpoint": "main"}}
j, a = hire("X", endpoint="consultant")
check("a job for the consultant skips an agent fixed to another model",
      j.name == "Shawn" and ran() == [1, 0], (j.name, a))
w.settings["agent_team"] = {"Julie": {"endpoint": "consultant"}}
w.settings["expert_api_key"] = ""
j, a = hire("X")
check("the consultant was removed: the main model, and it says so",
      ran() == [0, 1] and "no longer set up" in a, (ran(), a))
w.settings["expert_api_key"] = "k"
w.settings["agent_team"] = {}

# ══ 2. offline ═══════════════════════════════════════════════════════════════════════════════
print("=== 2. the model is offline ===")
j, a = hire("OFF", cons=[DOWN, DOWN], main=["did it on main."], endpoint="consultant")
check("*** offline at the start: one retry, then the main model does the job ***",
      ran() == [2, 1] and "did it on main." in j.report_text and
      MAIN.calls[0]["model"] == "m", (ran(), j.report_text[:300]))
check("*** the report tells the main AI ***", "'consultant' did not answer (" in j.report_text and
      "MAIN model" in j.report_text, j.report_text[:300])
check("*** the card says so ***", row(j)["fell"] == "consultant" and row(j)["model"] == "m", row(j))
saved = next(r for r in app.agents_of(w.chats["chats"]["c1"]) if r["id"] == j.uid)
check("... and still does after a restart of the app", saved["fell"] == "consultant", saved)
told = w._tool_check_agents()
check("the main AI gets it with check_agents", "did not answer" in told, told[:600])
del CONS.calls[:], MAIN.calls[:]
w._tool_message_agent(j.id, "FOLLOW")
time.sleep(0.1)
settle(j)
check("*** a follow-up tries the consultant again, and the card clears ***",
      ran() == [1, 0] and row(j)["fell"] == "" and row(j)["model"] == "big" and
      "did not answer" not in j.report_text, (ran(), row(j), j.report_text[:300]))
j, a = hire("BLIP", cons=[DOWN, "back."], endpoint="consultant")
check("*** one hiccup does not move the job to the main model ***",
      ran() == [2, 0] and row(j)["fell"] == "", (ran(), j.report_text[:200]))
j, a = hire("MID", cons=[tool("list_directory", path="."), DOWN, DOWN], main=["finished."],
            endpoint="consultant")
check("*** offline mid-job: the main model carries on from the same point ***",
      ran() == [3, 1] and "finished." in j.report_text and
      any(m.get("role") == "tool" for m in MAIN.calls[0]["messages"]), (ran(), j.report_text[:300]))
j, a = hire("BOTH", cons=[DOWN] * 2, main=[DOWN] * 4, endpoint="consultant")
check("both offline: it ends with an error, not a loop", len(CONS.calls) == 2 and
      len(MAIN.calls) <= 3 and "done." not in j.report_text, (ran(), j.state, j.report_text[:300]))

# ══ 2b. the reply limit ══════════════════════════════════════════════════════════════════════
print("=== 2b. the agents' reply limit ===")


def cap(v, **kw):
    w.settings["agent_max_tokens"] = v
    job, _a = hire("CAP", **kw)
    return [k.get("max_tokens") for k in MAIN.calls], job


real_win = app.agent_context_window
app.agent_context_window = lambda *a, **k: (262144, "test")
check("the default is 32768, in Settings too", app.DEFAULT_SETTINGS["agent_max_tokens"] == 32768 ==
      ss.FIELDS["agent_max_tokens"]["default"] == app.AGENT_OUTPUT_CEILING)
got = [cap(v)[0] for v in (32768, 50000, 5, 0, "junk")]
check("*** agents use the limit from Settings; 0 sends none ***",
      got == [[32768], [50000], [1024], [None], [32768]], got)
for msg in ("400 max_tokens is too large: 32768. This model supports at most 16384 completion tokens",
            "400 Invalid max_tokens value, the valid range is [1, 8192]"):
    got, j = cap(32768, main=[RuntimeError(msg), "fine."])
    check("*** a model with a smaller limit of its own: asked again without ours ***",
          got == [32768, None] and "fine." in j.report_text, (got, j.report_text[:300]))
got, j = cap(32768, main=[RuntimeError("400 bad max_tokens")] * 4)
check("... once, not in a loop", len(got) == 2, got)
app.agent_context_window = lambda *a, **k: (20000, "test")
got = cap(32768)[0]
check("a small window still gets only what is left", len(got) == 1 and 1024 <= got[0] < 20000, got)
app.agent_context_window = real_win
w.settings["agent_max_tokens"] = 32768

# ══ 3. reviewers that return nothing ═════════════════════════════════════════════════════════
print("=== 3. a reviewer's empty answer ===")
RV = {"name": "Reviewer-big", "model": "big", "where": "the consultant",
      "url": "http://cons/v1", "key": "k"}


def review(*script):
    CONS.calls[:], CONS.script[:] = [], list(script)
    return w._review_one(RV, "PROMPT", str(PROJ), {"changed": [], "added": [], "deleted": []})


r = review("", "- [bug] a.py:1 - x")
c2 = CONS.calls[-1]
check("*** an empty answer is asked again with thinking off ***",
      r["text"].startswith("- [bug]") and not r["error"] and
      c2.get("extra_body") == {"enable_thinking": False} and "tools" not in c2, (r, c2))
check("*** no token cap on any reviewer request: the model's own limit applies ***",
      len(CONS.calls) == 2 and not any("max_tokens" in k for k in CONS.calls), CONS.calls)
r = review("", TimeoutError("Request timed out."), "late")
check("a second ask that times out is not tried a third time", len(CONS.calls) == 2 and
      "timed out" in r["error"], r)
RV["url"] = "https://api.anthropic.com/v1/cons"
review("NO FINDINGS")
check("Claude's API, which requires the field, gets a large one",
      CONS.calls[0].get("max_tokens") == app.AGENT_OUTPUT_CEILING, CONS.calls[0].get("max_tokens"))
RV["url"] = "http://cons/v1"
r = review("", RuntimeError("400 unknown field enable_thinking"), "NO FINDINGS")
check("a server that refuses that setting is asked without it",
      r["text"] == "NO FINDINGS" and not r["error"] and "extra_body" not in CONS.calls[-1], r)
r = review("", "")
check("*** still empty: FAILED, after two requests ***", "empty answer twice" in r["error"] and
      len(CONS.calls) == 2, r)
r = review(RuntimeError("no tools here"), "", "")
check("*** the same for a consultant without tools ***", "empty answer twice" in r["error"], r)
r = review("", DOWN, DOWN)
check("it goes down on the second ask: FAILED with the reason", "connection refused" in r["error"], r)
bd = lambda n, *f: app.review_badge({"state": "done", "findings": n, "reviewers": ["a", "b"],  # noqa
                                     "failed": list(f)})
check("*** the badge counts who really reviewed ***",
      [bd(0), bd(0, "a"), bd(2, "a"), bd(0, "a", "b")] ==
      ["clean", "clean \u00b7 1 of 2 reviewed", "2 findings \u00b7 1 of 2 reviewed", "review failed"],
      [bd(0), bd(0, "a"), bd(2, "a"), bd(0, "a", "b")])
w.settings["agent_review"] = True
j, a = hire("EDIT", mode="edit", folder=str(PROJ), cons=["", ""],
            main=[tool("write_local_file", path="new.txt", content="x\n"), "made it.", "NO FINDINGS"])
end = time.time() + 30
while time.time() < end and (j.review or {}).get("state") != "done":
    time.sleep(0.02)
check("*** a whole run: the report says only 1 of 2 reviewed it ***",
      "ONLY 1 OF 2 REVIEWERS" in j.report_text and row(j)["review"] == "clean \u00b7 1 of 2 reviewed",
      (j.review, j.report_text[-600:]))

# ══ 4. what is still to apply ════════════════════════════════════════════════════════════════
print("=== 4. work to apply ===")
check("the card counts the change", row(j)["pending"] == 1, row(j))
(pathlib.Path(j.ws_path) / "PROGRESS.md").write_text("notes", encoding="utf-8")
check("*** its PROGRESS.md notes are not work ***", app.agent_pending(j.ws_path) == 1 and
      not any("PROGRESS" in str(x) for x in app.agent_workspace_diff(j.ws_path)["added"]))
w._agent_apply_from(j.ws_path, "t", None, checkpoint=False)
check("*** applied: nothing left on the card ***", row(j)["pending"] == 0 and
      (PROJ / "new.txt").is_file(), row(j))
w.settings["agent_review"] = False

# ══ 5. the pages ═════════════════════════════════════════════════════════════════════════════
print("=== 5. the pages ===")
api = type("H", (), {})()
api._settings = {"server_url": URL, "model_name": "m", "endpoints": []}
api._lock = threading.RLock()
api._persist = lambda: True
check("Consultant cannot be saved before one is set up, Main can",
      sw.Api.team_save(api, "Julie", "", "consultant", "")["ok"] is False and
      sw.Api.team_save(api, "Julie", "", "main", "")["ok"] is True)
api._settings.update(expert_server_url="http://cons/v1", expert_api_key="SECRET", expert_model="big")
check("then it can, and no key reaches the page",
      sw.Api.team_save(api, "Julie", "", "consultant", "")["ok"] is True and
      "SECRET" not in json.dumps(sw.Api.team_list(api)))
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA
import _browser as BRW                                           # noqa: E402
if not BRW.browser_available():
    print("*** SKIP: no chromium - the 1.2.148 page checks are UNVERIFIED. ***")
else:
    html = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8").replace(
        "__PAYLOAD__", json.dumps(sw.build_payload({"server_url": URL}), ensure_ascii=False))

    def menu(st):
        api._settings = st
        stub = ("<script>window.pywebview={api:new Proxy({team_list:async()=>(%s)},"
                "{get:(t,k)=>t[k]||(async()=>({ok:true}))})};</script>"
                % json.dumps(sw.Api.team_list(api)))
        k = html.find("<head>") + 6
        return BRW.run_html(html[:k] + stub + html[k:], r"""
          return (async () => {
            const sleep = (ms) => new Promise(r => setTimeout(r, ms));
            await sleep(300);
            [...document.querySelectorAll('#navlist .nav-item')].find(b => /Team/.test(b.textContent)
              && !/agent/i.test(b.textContent)).click();
            await sleep(500);
            const s = document.querySelector('[data-member="Julie"] [data-f="endpoint"]');
            return {v: s.value, o: [...s.options].map(x => x.textContent + (x.disabled ? "!" : ""))};
          })();""")
    m = menu(dict(api._settings, endpoints=[{"name": "deep", "server_url": URL, "model": "d"}]))
    check("*** the Team model menu: Auto, Main model, Consultant, then Subagents ***",
          m == {"v": "consultant", "o": ["Auto", "Main model", "Consultant", "deep (Subagents)"]} or
          (m.get("v"), m.get("o")) == ("consultant", ["Auto", "Main model", "Consultant",
                                                      "deep (Subagents)"]), m)
    m = menu({"server_url": URL, "model_name": "m"})
    check("no consultant: shown, and cannot be picked",
          m.get("v") == "" and m.get("o") == ["Auto", "Main model", "Consultant (not set up)!"], m)

    def R_(i, state, **kw):
        r = {"id": i, "task": "long task text " + i, "title": "Title " + i, "state": state, "steps": 2,
             "calls": 3, "chars": 9, "dur": 75.0, "ts": 1, "preview": "reading " + i, "name": "N" + i,
             "agent": "ag" + i, "team": 1, "live": 0, "need": 0, "tasks": 1, "folder": "F" + i,
             "workspace": "C:\\F" + i, "endpoint": "", "model": "mm", "review": "", "pending": 0}
        r.update(kw)
        return r
    ROWS = [R_("1", "waiting_permission", need=1), R_("2", "running", live=1, role="tester",
                                                      endpoint="consultant"),
            R_("3", "running", live=1, fell="consultant"), R_("4", "idle", review="reviewing\u2026"),
            R_("5", "idle", pending=2, review="clean \u00b7 1 of 2 reviewed"), R_("6", "error")]
    out = BRW.run_html(BRW.shell_doc(chrome={"panel_agents": ROWS, "panel_open": True,
                                             "panel_width": 380}), r"""
      return (async () => {
        const sleep = (ms) => new Promise(r => setTimeout(r, ms)), out = {};
        await sleep(300);
        openPanelTab("agents"); await sleep(300);
        const q = (s) => [...document.querySelectorAll("#panelBody " + s)];
        const seen = () => q(".acard").filter(e => e.offsetHeight).map(e => e.dataset.run).join("");
        const card = (i) => q('.acard[data-run="' + i + '"]')[0];
        out.seen0 = seen();
        out.head = q(".ssum b")[0].textContent;
        out.fin = q(".afinh")[0].textContent;
        out.pops = q(".acard [data-pop]").length;
        out.c2 = card("2").textContent; out.c3 = card("3").querySelector(".awhere").textContent;
        out.c4 = card("4").querySelector(".p-state").textContent;
        out.rev = card("5").querySelector(".arev").className;
        card("2").querySelector("[data-pop]").click(); await sleep(100);
        out.pop = window.__calls.filter(c => c[0] === "panel_agent_popout").map(c => c[1][0]);
        out.selAfterPop = q(".acard.sel").length;
        q(".afinh")[0].click(); await sleep(50); out.seen1 = seen();
        q(".afinh")[0].click(); await sleep(50); out.seen2 = seen();
        card("2").click(); await sleep(200);
        out.open = card("2").classList.contains("sel") && /2 steps/.test(card("2").textContent);
        card("2").querySelector(".ahd").click(); await sleep(50);
        out.closed = q(".acard.sel").length === 0;
        return out;
      })();""")
    out = out if isinstance(out, dict) else {"raw": out}
    check("*** only agents at work are shown, the one needing the user first ***",
          out.get("seen0") == "1234" and out.get("head") == "4 active", out)
    check("*** the rest are folded under Finished, with what is left to apply ***",
          "Finished (2)" in out.get("fin", "") and "1 has changes to apply" in out["fin"] and
          out.get("seen1") == "123456" and out.get("seen2") == "1234", out)
    check("*** a card: name, role, title, what it is doing, model and time - no costs or steps ***",
          all(x in out.get("c2", "") for x in ("N2", "tester", "Title 2", "Now: reading 2",
                                               "Consultant \u00b7 1m 15s")) and
          "steps" not in out["c2"], out.get("c2"))
    check("*** an offline model is on the card ***",
          "Consultant offline, using main model" in out.get("c3", ""), out.get("c3"))
    check("a reviewed agent still counts as active", out.get("c4") == "Being reviewed", out.get("c4"))
    check("*** every card has Pop out; it opens that agent and not the card ***",
          out.get("pops") == 6 and out.get("pop") == ["2"] and out.get("selAfterPop") == 0, out)
    check("*** a half-done review is not green ***", "clean" not in out.get("rev", "clean"),
          out.get("rev"))
    check("the details are in the opened card, and its header closes it",
          out.get("open") and out.get("closed"), out)

print("\n%d passed, %d failed" % (ok, fail))
shutil.rmtree(tmp, ignore_errors=True)
sys.stdout.flush()
os._exit(1 if fail else 0)
