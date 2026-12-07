"""v1.2.146 (SOW 2026-12-06 H4): two review agents check every edit agent's changes - report only.

Claims, each proved against the real app object:

1. Who reviews: Reviewer A on the main AI's model, Reviewer B on the consultant. No consultant (or
   switched off for reviews, or the same model as A): only A, and the report says why. Names are
   Reviewer-<model>.
2. When: an EDIT agent that finished a task WITH changes. A read agent, or an edit with no
   changes, is not reviewed; Settings -> agent_review off means no reviews.
3. Before the lead hears: while the reviews run the work is NOT announced (team inbox, wake-up
   check, check_agents) - check_agents says it is under review and waits for it. When they end,
   ONE report carries the agent's work and both reviews, findings counted, places both reviewers
   raised marked, and the lead is woken then (not before).
4. Report only: a reviewer is offered exactly read_local_file / search_files / list_directory;
   it can read the agent's copy; anything else it calls is refused and nothing changes.
5. A consultant that cannot use tools gets the changes inline in one request; a consultant that
   fails is reported as FAILED while Reviewer A's review still counts.
6. At most two automatic rounds per agent; after that the report says how to ask, and
   check_agents(review=...) runs one more.
7. apply_agent_changes mentions the findings (informs, never blocks); the Agents tab has a badge;
   the durable row carries the reviewed report.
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
        print("FAIL %s %s" % (name, str(extra)[:700]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH4_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

NS = types.SimpleNamespace
URL = "http://127.0.0.1:9/v1"
URL2 = "http://127.0.0.1:8/v1"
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
WS = tmp / "ws"
PROJ_ROOT = WS / "projects"
PROJ_ROOT.mkdir(parents=True, exist_ok=True)
app.projects_root = lambda: PROJ_ROOT
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)
AG = WS / "Agents"
PROJ = WS / "shop"


def put(rel, text, root=WS):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


APP0 = "def total(xs):\n    return sum(xs) - 1\n"
put("app.py", APP0, PROJ)

# ══ 1. who reviews (pure) ════════════════════════════════════════════════════════════════════
print("=== 1. who reviews ===")
E = app.review_endpoints
base = {"server_url": URL, "api_key": "", "model_name": "m"}
r1, n1 = E(dict(base))
check("*** no consultant: only Reviewer A, on the main AI's model ***",
      len(r1) == 1 and r1[0]["name"] == "Reviewer-m" and r1[0]["url"] == URL, r1)
check("... and the note says why", n1 == "one reviewer (no consultant configured)", n1)
full = dict(base, expert_server_url=URL2, expert_api_key="k", expert_model="gem/x-1")
r2, n2 = E(full)
check("*** consultant set up: Reviewer B on it, named after its model ***",
      len(r2) == 2 and r2[1]["name"] == "Reviewer-gem-x-1" and r2[1]["url"] == URL2 and
      r2[1]["model"] == "gem/x-1" and n2 == "", (r2, n2))
check("a half-configured consultant (no key) counts as none",
      len(E(dict(full, expert_api_key=""))[0]) == 1)
r3, n3 = E(dict(full, agent_review_consultant=False))
check("consultant switched off for reviews: one reviewer, and why",
      len(r3) == 1 and "switched off" in n3, n3)
r4, n4 = E(dict(base, expert_server_url=URL, expert_api_key="k", expert_model="m"))
check("*** the consultant IS the main model: one reviewer (no second copy) ***",
      len(r4) == 1 and "same model" in n4, n4)
F = app.review_findings
check("findings are counted by kind",
      F("- [bug] a.py:1 - x\n* [RISK] b.py:2 - y\n1. [nit] c.py:3 - z\n[bug] d.py:4") ==
      {"bug": 2, "risk": 1, "nit": 1})
check("NO FINDINGS counts zero", F("NO FINDINGS\nchecked total()") == {"bug": 0, "risk": 0, "nit": 0})
check("places are read from finding lines only",
      app.review_locations("- [bug] src/App.py:12 - x\nsee other.py:9") == {"src/app.py:12"})
sec, tot = app.review_section(
    [{"name": "Reviewer-m", "where": "w", "text": "- [bug] app.py:2 - off by one"},
     {"name": "Reviewer-g", "where": "c", "text": "- [risk] ./app.py:2 - same\n- [nit] x.py:1 - y"}],
    "", 1)
check("the section marks a place BOTH reviewers raised, and totals the findings",
      "Raised by BOTH reviewers: app.py:2" in sec and tot == 3, sec)

# ══ the app ══════════════════════════════════════════════════════════════════════════════════
import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agents_dir": str(AG), "agent_autowake": False,
                   "agent_notify": False, "server_url": URL, "model_name": "m", "api_key": "",
                   "expert_server_url": URL2, "expert_api_key": "k", "expert_model": "gem/x-1"})
perms = w.settings.setdefault("tool_permissions", {})
perms.update({"write_local_file": "always", "edit_local_file": "always",
              "apply_agent_changes": "always"})
app._sync_active_file_workspace(w.settings)
app.sync_agents_dir(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()
WAKES = []
w._agent_autowake_request = lambda cid: WAKES.append((cid, time.time()))


def resp(text="", tool_calls=None, usage=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=usage)


def tcall(cid, name, args):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


GATE_B = threading.Event()
GATE_B.set()


class Brain:
    """One fake server for everyone. Agents read AGENT (a queue). Reviewers are told apart by the
    model they are asked for: A = 'm', B = 'gem/x-1'. Each reviewer's behaviour is swappable."""
    def __init__(self):
        self.chat = NS(completions=self)
        self.agent = []
        self.rev_calls = {"m": [], "gem/x-1": []}
        self.rev_a = None
        self.rev_b = None
        self.lock = threading.Lock()

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        msgs = kw.get("messages") or []
        if msgs and "CODE REVIEWER" in str(msgs[0].get("content") or ""):
            with self.lock:
                self.rev_calls.setdefault(kw.get("model"), []).append(kw)
            fn = self.rev_a if kw.get("model") == "m" else self.rev_b
            return fn(kw)
        with self.lock:
            return self.agent.pop(0) if self.agent else resp("done.")


def tool_msgs(kw):
    return [m for m in (kw.get("messages") or []) if m.get("role") == "tool"]


def rev_a_reads(kw):
    """A reads the changed file first, then reports a bug on it."""
    if not tool_msgs(kw):
        return resp("", [tcall("ra1", "read_local_file",
                               {"path": os.path.join(CUR_WS[0], "app.py")})])
    return resp("- [bug] app.py:2 - total() now ignores negatives - total([-1]) gives 0",
                usage={"prompt_tokens": 500, "completion_tokens": 40})


def rev_b_gated(kw):
    GATE_B.wait(30)
    return resp("- [risk] app.py:2 - no test for an empty list")


CUR_WS = [""]
B = Brain()
B.rev_a, B.rev_b = rev_a_reads, rev_b_gated
w._get_client = lambda: B
w._client_for = lambda *a, **k: B


def wait_until(pred, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if pred():
                return True
        except Exception:
            pass
        time.sleep(0.02)
    return False


def chat(cid):
    w.chats["chats"][cid] = {"title": cid, "messages": [{"role": "user", "content": "go"}],
                             "created": 0, "updated": 0}
    w.chats["order"].append(cid)
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._run_project = ""
    w._run_temperature = None
    w._stop_event.clear()


def hire(task, **kw):
    w._delegate_calls_this_turn = 0
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    return (w._agent_reg()[ids[0]] if ids else None), ack


def edit_script(new_text="sum(xs)"):
    return [resp("", [tcall("e1", "edit_local_file", {"path": "app.py", "edits": [
                {"old_text": "sum(xs) - 1", "new_text": new_text}]})]),
            resp("Fixed total().")]


def badge(j):
    rows = [r for r in w._panel_agents(w.chats["chats"][j.chat_id]) if r.get("id") == j.uid]
    return rows[0].get("review") if rows else None


# ══ 2/3/4. the main flow: two reviewers, the lead hears only after ═══════════════════════════
print("=== 3. reviews run before the lead hears ===")
chat("c1")
GATE_B.clear()
B.agent = edit_script()
j1, a1 = hire("Fix the off-by-one in total().", folder=str(PROJ))
check("hired", j1 is not None, a1)
check("the agent finishes its task", wait_until(lambda: j1.state == "idle", 60), j1.state)
CUR_WS[0] = j1.ws_path
check("*** its work is now UNDER REVIEW ***",
      wait_until(lambda: w._agent_reviewing(j1), 10), j1.review)
check("both reviewers are on it, by name",
      j1.review.get("reviewers") == ["Reviewer-m", "Reviewer-gem-x-1"], j1.review)
check("Reviewer A finishes while B is still working",
      wait_until(lambda: len(B.rev_calls["m"]) >= 2, 20), len(B.rev_calls["m"]))
time.sleep(0.2)
check("*** still reviewing: the team inbox does NOT announce the work ***",
      w._agent_reviewing(j1) and "finished task" not in w._agent_inbox_take("c1"))
check("... the wake-up check sees nothing to wake the lead for",
      not w._agent_inbox_pending("c1"))
cka = w._tool_check_agents()
check("*** check_agents says it is being reviewed - and hands over NO report yet ***",
      "being REVIEWED" in cka and "Fixed total()" not in cka, cka)
check("the Agents tab shows 'reviewing...'", badge(j1) == "reviewing…", badge(j1))
check("the lead was not woken while reviews ran", not WAKES, WAKES)
GATE_B.set()
check("*** the reviews end ***", wait_until(lambda: not w._agent_reviewing(j1), 30), j1.review)
rep = j1.report_text
check("*** ONE report: the agent's work and both reviews ***",
      "Fixed total()" in rep and "# Review (round 1)" in rep and
      "## Reviewer-m (the main AI's model) - 1 finding(s)" in rep and
      "## Reviewer-gem-x-1 (the consultant) - 1 finding(s)" in rep, rep[-1500:])
check("the place both raised is marked", "Raised by BOTH reviewers: app.py:2" in rep, rep[-600:])
check("the lead is told it decides", "You decide: apply as is" in rep)
check("*** NOW the inbox announces it ***", "finished task 1" in w._agent_inbox_take("c1"))
check("*** and the lead is woken now ***", wait_until(lambda: len(WAKES) == 1, 5), WAKES)
ckb = w._tool_check_agents(ids=[j1.id])
check("check_agents delivers the report WITH the reviews",
      "Fixed total()" in ckb and "# Review (round 1)" in ckb, ckb[-400:])
check("the Agents tab badge counts the findings", badge(j1) == "2 findings", badge(j1))
row = next((r for r in w.chats["chats"]["c1"].get("agents") or [] if r.get("id") == j1.uid), {})
check("the durable row carries the reviewed report",
      "# Review (round 1)" in str(row.get("report")) and row.get("review") == "2 finding(s)",
      row.get("review"))
_none = {"messages": [{}, {"content": ""}]}
ka = B.rev_calls["m"][0] if B.rev_calls["m"] else _none
offered = sorted(t["function"]["name"] for t in (ka.get("tools") or []))
check("*** a reviewer is offered ONLY the three read tools ***",
      offered == sorted(app.REVIEW_TOOLS), offered)
ra_tool = tool_msgs(B.rev_calls["m"][1]) if len(B.rev_calls["m"]) > 1 else []
check("*** Reviewer A could read the agent's changed file ***",
      ra_tool and "return sum(xs)" in str(ra_tool[0].get("content")) and
      "- 1" not in str(ra_tool[0].get("content")), ra_tool)
ua = str(ka["messages"][1]["content"])
check("the reviewer is given the task, the agent's folder, the real folder and the changes",
      "Fix the off-by-one" in ua and j1.ws_path in ua and str(PROJ.resolve()) in ua and
      "# Changes" in ua, ua[:800])
check("the reviewers' bill is kept with the review",
      any(b.get("tok_in") == 500 for b in j1.review.get("bill") or []), j1.review.get("bill"))
check("the real file was not touched by any of it",
      (PROJ / "app.py").read_text(encoding="utf-8") == APP0)

# ══ 7. apply mentions the findings ═══════════════════════════════════════════════════════════
print("=== 7. apply informs ===")
ap = w._execute_tool("apply_agent_changes", {"id": j1.id})
check("*** apply goes ahead and names the findings ***",
      "Applied 1" in ap and "reviewers raised 2 finding(s)" in ap, ap)
(PROJ / "app.py").write_text(APP0, encoding="utf-8")

# ══ 6. rounds ════════════════════════════════════════════════════════════════════════════════
print("=== 6. two automatic rounds, then on request ===")
B.agent = [resp("", [tcall("e2", "write_local_file", {"path": "extra.py", "content": "X=1\n"})]),
           resp("Added extra.")]
w._tool_message_agent(id=j1.id, text="Address the findings.")
check("a follow-up with changes is reviewed again (round 2)",
      wait_until(lambda: j1.task_no == 2 and j1.state == "idle" and
                 (j1.review or {}).get("round") == 2 and not w._agent_reviewing(j1), 60),
      j1.review)
check("round 2's review is in the new report", "# Review (round 2)" in j1.report_text)
B.agent = [resp("", [tcall("e3", "write_local_file", {"path": "more.py", "content": "Y=1\n"})]),
           resp("Added more.")]
n_rev = len(B.rev_calls["m"])
w._tool_message_agent(id=j1.id, text="One more change.")
wait_until(lambda: j1.task_no == 3 and j1.state == "idle", 60)
time.sleep(0.5)
check("*** a third round is NOT automatic ***",
      not w._agent_reviewing(j1) and len(B.rev_calls["m"]) == n_rev and
      (j1.review or {}).get("round") == 2, j1.review)
check("... and the report says how to ask for one",
      "check_agents(review=\"%s\")" % j1.id in j1.report_text, j1.report_text[-400:])
rq = w._tool_check_agents(review=j1.id)
check("*** check_agents(review=...) runs one more ***",
      rq.startswith("Review started for") and "round 3" in rq, rq)
check("it finishes", wait_until(lambda: not w._agent_reviewing(j1), 30) and
      "# Review (round 3)" in j1.report_text, j1.review)
check("asking twice at once is answered, not doubled",
      "already being reviewed" in (lambda: (GATE_B.clear(), w._tool_check_agents(review=j1.id),
                                            w._tool_check_agents(review=j1.id))[2])(), "")
GATE_B.set()
wait_until(lambda: not w._agent_reviewing(j1), 30)

# ══ 2. what is not reviewed ══════════════════════════════════════════════════════════════════
print("=== 2. what is not reviewed ===")
chat("c2")
n_rev = len(B.rev_calls["m"])
B.agent = [resp("Looked; nothing to change.")]
jr, ar = hire("Have a look.", mode="read")
wait_until(lambda: jr.state == "idle", 60)
B.agent = [resp("Nothing needed changing.")]
je, ae = hire("Check it.", folder=str(PROJ))
wait_until(lambda: je.state == "idle", 60)
time.sleep(0.4)
check("*** a read agent and an edit with no changes are not reviewed ***",
      not jr.review and not je.review and len(B.rev_calls["m"]) == n_rev,
      (jr.review, je.review))
w.settings["agent_review"] = False
B.agent = edit_script("sum(xs) + 0")
jo, ao = hire("Fix it.", folder=str(PROJ))
wait_until(lambda: jo.state == "idle", 60)
time.sleep(0.4)
check("reviews switched off: none", not jo.review and len(B.rev_calls["m"]) == n_rev, jo.review)
w.settings["agent_review"] = True

# ══ 1b. one reviewer when there is no consultant ═════════════════════════════════════════════
print("=== 1b. no consultant ===")
w.settings["expert_api_key"] = ""
B.agent = edit_script()
j5, a5 = hire("Fix it again.", folder=str(PROJ))
CUR_WS[0] = ""
wait_until(lambda: j5.state == "idle", 60)
CUR_WS[0] = j5.ws_path
wait_until(lambda: not w._agent_reviewing(j5) and j5.review, 30)
check("*** only Reviewer A, and the report says why ***",
      j5.review.get("reviewers") == ["Reviewer-m"] and
      "one reviewer (no consultant configured)" in j5.report_text, j5.review)
check("the badge says one reviewer", "1 reviewer" in str(badge(j5)), badge(j5))
w.settings["expert_api_key"] = "k"

# ══ 4b. a reviewer that tries to write ═══════════════════════════════════════════════════════
print("=== 4b. a reviewer cannot change anything ===")


def rev_a_writes(kw):
    if not tool_msgs(kw):
        return resp("", [tcall("w1", "write_local_file",
                               {"path": os.path.join(CUR_WS[0], "app.py"), "content": "HACK\n"}),
                         tcall("w2", "run_shell", {"command": "echo hi > owned.txt"})])
    return resp("NO FINDINGS\nchecked total()")


B.rev_a = rev_a_writes
B.rev_b = lambda kw: resp("NO FINDINGS\nlooked at app.py")
B.agent = edit_script()
j6, a6 = hire("Fix once more.", folder=str(PROJ))
wait_until(lambda: j6.state == "idle", 60)
CUR_WS[0] = j6.ws_path
wait_until(lambda: not w._agent_reviewing(j6) and j6.review, 30)
tw = tool_msgs(B.rev_calls["m"][-1]) if B.rev_calls["m"] else []
check("*** write_local_file and run_shell from a reviewer are refused ***",
      len(tw) == 2 and all("a reviewer may only read" in str(m.get("content")) for m in tw), tw)
check("*** nothing changed: the agent's copy still has the agent's fix, no new file ***",
      (pathlib.Path(j6.ws_path) / "app.py").read_text(encoding="utf-8").endswith("sum(xs)\n") and
      not (pathlib.Path(j6.ws_path) / "owned.txt").exists() and not (WS / "owned.txt").exists())
check("a clean review reads 'no findings' and the badge 'clean'",
      "- no findings" in j6.report_text and badge(j6) == "clean", (badge(j6), j6.report_text[-500:]))

# ══ 5. a consultant without tools, and one that fails ════════════════════════════════════════
print("=== 5. consultant without tools / failing ===")
B.rev_a = lambda kw: resp("NO FINDINGS\nchecked")
INLINE = []


def rev_b_no_tools(kw):
    if kw.get("tools"):
        raise RuntimeError("400: this model does not support tools")
    INLINE.append(kw)
    return resp("- [nit] app.py:2 - name it clearly")


B.rev_b = rev_b_no_tools
B.agent = edit_script()
j7, a7 = hire("Fix and check.", folder=str(PROJ))
wait_until(lambda: j7.state == "idle", 60)
wait_until(lambda: not w._agent_reviewing(j7) and j7.review, 30)
check("*** a consultant that rejects tools is asked once with the changes inline ***",
      INLINE and "full text after the change" in str(INLINE[0]["messages"][1]["content"]) and
      "return sum(xs)" in str(INLINE[0]["messages"][1]["content"]), INLINE[:1])
check("... and the report says so", "had no tools, so it was given the changes inline" in
      j7.report_text and "1 finding(s)" in j7.report_text, j7.report_text[-600:])


def rev_b_down(kw):
    raise ConnectionError("consultant unreachable")


B.rev_b = rev_b_down
B.rev_a = lambda kw: resp("- [bug] app.py:2 - still wrong")
B.agent = edit_script()
j8, a8 = hire("Fix it, last time.", folder=str(PROJ))
wait_until(lambda: j8.state == "idle", 60)
wait_until(lambda: not w._agent_reviewing(j8) and j8.review, 30)
check("*** a failing consultant is reported FAILED; Reviewer A's finding still counts ***",
      "## Reviewer-gem-x-1 (the consultant) - FAILED: ConnectionError" in j8.report_text and
      j8.review.get("findings") == 1 and j8.review.get("failed") == ["Reviewer-gem-x-1"],
      (j8.review, j8.report_text[-700:]))
check("the review always ends - never left 'reviewing'", not w._agent_reviewing(j8))
check("an agent cannot ask for a review", "only the lead" in (
    lambda: (setattr(app._agent_state(), "ctx", j8.ctx), w._tool_check_agents(review=j8.id),
             setattr(app._agent_state(), "ctx", None))[1])())
check("the real project file is untouched by every review",
      (PROJ / "app.py").read_text(encoding="utf-8") == APP0)

page_src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
check("the reviewers' tool list is exactly the three read tools",
      app.REVIEW_TOOLS == ("read_local_file", "search_files", "list_directory"))

for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
GATE_B.set()
app.sync_agents_dir({})
print("\nAGENT REVIEW (H4) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
