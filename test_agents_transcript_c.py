# -*- coding: utf-8 -*-
r"""Agent-team SOW Batch C: watching an agent work.

THE CLAIMS THIS SUITE PROTECTS:

1. A window opened MID-RUN shows the tool call the agent is executing right now - the call is
   recorded as running BEFORE it executes, not after it returns (section 2).

2. The window costs nothing when nothing happens. The page polls a DELTA (entries after the last
   seq it has); a poll with nothing new returns no entries and changed=False, so the page does
   not repaint - the same pump-cost rule as the Live tab (section 3).

3. The card keeps one id from running to finished, so an open window does not vanish when its
   agent ends (section 4).

4. A transcript survives a restart: it is in a .jsonl file named by the chat row, not only in
   memory (section 5). It is contained to its own conversation, its name is validated before it
   is opened, and it is pruned with its chat - never as a workspace (sections 6, 7).
"""
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agC_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": ""})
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
# Workspaces AND transcripts go to a temp root: the prune checks below delete directories, and
# they must never do that in the real app folder.
AGROOT = tmp / "_agents"
app.agent_workspace_root = lambda: AGROOT

WS = tmp / "ws"
WS.mkdir(exist_ok=True)
(WS / "notes.md").write_text("NOTES-BODY\n", encoding="utf-8")
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
check("WebApp() built headlessly", w is not None)
# Batch D: a background agent's permission "ask" is now a CARD that waits for the user. This suite
# predates it and relies on the old headless outcome (no window -> refused at once); the card is
# tested in test_agents_employees_d.py.
w._agent_permission_card = lambda job, name, args, dec: w._ask_permission_modal(name, args, dec)
# ...and auto-wake (D2) would start real lead turns here, where tools are called with no turn
# running. Tested in the D suite.
w.settings["agent_autowake"] = False


def resp(text="", tool_calls=None, usage=None):
    msg = types.SimpleNamespace(content=text, tool_calls=tool_calls or [],
                                reasoning_content=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, delta=None)],
                                 usage=usage)


def tcall(cid, name, args):
    return types.SimpleNamespace(id=cid, function=types.SimpleNamespace(
        name=name, arguments=json.dumps(args)))


class Client:
    def __init__(self, child):
        self.child = child
        self.n = 0
        self.chat = types.SimpleNamespace(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        n = self.n
        self.n += 1
        return self.child(kw, n)


def use(client):
    w._get_client = lambda: client
    w._client_for = lambda *a, **k: client
    return client


def new_chat(title):
    cid = "c%d_%s" % (len(w.chats["chats"]) + 1, title)
    w.chats["chats"][cid] = {"title": title, "messages": [{"role": "user", "content": "go"}],
                             "created": 0, "updated": 0}
    w.chats["order"].append(cid)
    return cid


def as_lead(cid):
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._run_project = ""
    w._run_temperature = None
    w._delegate_calls_this_turn = 0
    w._stop_event.clear()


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


def hire(task, **kw):
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    return w._agent_reg()[ids[0]] if ids else None


USAGE = {"prompt_tokens": 1000, "completion_tokens": 50}

# ══ 1. module pieces ════════════════════════════════════════════════════════════════
print("=== 1. names and bounds ===")
nm = app.agent_transcript_name("c1_x", "0123456789ab")
check("a transcript name is <chat>__<uid>.jsonl", nm == "c1_x__0123456789ab.jsonl", nm)
check("odd characters in a chat id are made safe",
      app.agent_transcript_name("a/b\\c:d", "0123456789ab").startswith("a_b_c_d__"))
check("a valid name resolves inside the transcript folder",
      app.agent_transcript_path(nm) == AGROOT / app.AGENT_TRANSCRIPT_DIR / nm)
for bad in ("../x__0123456789ab.jsonl", "..\\..\\evil.jsonl", "x.jsonl", "", "c1__ZZZZ.jsonl",
            "a__0123456789ab.jsonl/../../b"):
    check("a crafted name %r is refused" % bad, app.agent_transcript_path(bad) is None)
j0 = app._AgentJob("agX", "cz", "n", "t", "", "", app.AgentContext("cz"))
for i in range(app.AGENT_VIEW_KEEP + 50):
    j0.log_add("assistant", "e%d" % i)
ents, last, first = j0.log_since(0)
check("the in-memory tail is bounded", len(ents) == app.AGENT_VIEW_KEEP, len(ents))
check("and says where it starts", first == 51 and last == app.AGENT_VIEW_KEEP + 50, (first, last))
check("seqs are strictly increasing", [e["seq"] for e in ents] == list(range(51, last + 1)))
big = j0.log_add("result", "x" * (app.AGENT_ENTRY_MAX_CHARS * 3))
check("one entry's text is capped and says so",
      len(j0.log[-1]["text"]) < app.AGENT_ENTRY_MAX_CHARS + 100
      and "not kept in the transcript" in j0.log[-1]["text"], len(j0.log[-1]["text"]))
s0 = j0.seq
j0.log_add("assistant", "bump")
check("a new entry bumps the repaint signal _agent_tick watches", j0.seq == s0 + 1)

# ══ 2. a window opened mid-run ═══════════════════════════════════════════════════════
print("\n=== 2. the window shows the call being executed ===")
gate = threading.Event()
_orig_exec = w._execute_tool


def slow_exec(name, args, *a, **k):
    if name == "list_directory" and getattr(app._agent_state(), "ctx", None) is not None:
        gate.wait(30)
    return _orig_exec(name, args, *a, **k)


def child2(kw, n):
    if n == 0:
        return resp("Let me look around first.",
                    [tcall("c-1", "list_directory", {"path": str(WS)})], USAGE)
    if n == 1:
        return resp("", [tcall("c-2", "write_local_file", {"path": "/etc/x", "content": "y"}),
                         tcall("c-3", "ask_user_question", {"question": "?"})], USAGE)
    return resp("FINAL-REPORT: notes.md exists.", None, USAGE)


w._execute_tool = slow_exec
use(Client(child2))
cid = new_chat("watch")
as_lead(cid)
job = hire("Look at the workspace.", name="watcher")
uid = job.uid
check("the running call is in the transcript",
      wait_until(lambda: any(e["kind"] == "call" for e in job.log_since(0)[0]), 30))
v = w._panel_agent_transcript(cid, uid, 0)
kinds = [e["kind"] for e in v["entries"]]
check("the window answers for a live agent", v["ok"] and v["live"] and v["state"] == "running", v)
check("it opens with the brief and the task", kinds[:2] == ["brief", "task"], kinds)
check("the task entry names the endpoint and the workspace",
      v["entries"][1].get("endpoint") == "primary" and v["entries"][1].get("workspace"),
      v["entries"][1])
check("the agent's own words before the call are there",
      any(e["kind"] == "assistant" and "look around" in e.get("text", "") for e in v["entries"]))
calls = [e for e in v["entries"] if e["kind"] == "call"]
check("*** the executing tool call is shown, marked running ***",
      calls and calls[-1]["name"] == "list_directory" and calls[-1]["state"] == "running",
      calls)
check("*** and it has no result yet (it really is mid-call) ***",
      not any(e["kind"] == "result" and e.get("id") == "c-1" for e in v["entries"]))
check("its arguments are shown", str(WS).replace("\\", "\\\\") in calls[-1].get("args", "")
      or str(WS) in calls[-1].get("args", ""), calls[-1].get("args"))
check("the roster carries name, agent id and tokens",
      any(r["id"] == uid and r.get("name") == job.name and r.get("agent") == job.id
          and r.get("tokens", 0) >= 1000 for r in w._panel_agents(w.chats["chats"][cid])),
      w._panel_agents(w.chats["chats"][cid]))
check("the live card's activity names the call", "list_directory" in job.activity, job.activity)

# ══ 3. deltas and the no-change poll ════════════════════════════════════════════════
print("\n=== 3. deltas; nothing new means no repaint ===")
nxt = v["next"]
v2 = w._panel_agent_transcript(cid, uid, nxt)
check("*** a poll with nothing new returns no entries ***", v2["ok"] and v2["entries"] == [], v2)
check("*** and changed=False, so the page does not repaint ***", v2["changed"] is False, v2)
check("and next stays where it was", v2["next"] == nxt, (v2["next"], nxt))
w._chrome_dirty = False
w._agent_paint_t = time.time()
w._agent_sig = tuple((j.id, j.state) for j in w._agent_reg().values())
w._agent_seq_seen = sum(j.seq for j in w._agent_reg().values())
w._agent_tick()
check("an idle agent does not dirty chrome", w._chrome_dirty is False)
gate.set()
check("the agent finishes", wait_until(lambda: job.state in app.AGENT_TERMINAL, 30), job.state)
w._execute_tool = _orig_exec
v3 = w._panel_agent_transcript(cid, uid, nxt)
check("the next poll brings ONLY the new entries", v3["entries"] and
      all(e["seq"] > nxt for e in v3["entries"]), [e["seq"] for e in v3["entries"]])
check("including the call's result, paired by id",
      any(e["kind"] == "result" and e.get("id") == "c-1" and "notes.md" in e.get("text", "")
          for e in v3["entries"]), v3["entries"][:3])
check("refused calls are recorded as refused, with the refusal",
      any(e["kind"] == "call" and e["name"] == "ask_user_question" and e["state"] == "refused"
          for e in v3["entries"]) and
      any(e["kind"] == "result" and e.get("id") == "c-3" and e["state"] == "error"
          for e in v3["entries"]))
check("a jailed write is recorded with its jail error",
      any(e["kind"] == "result" and e.get("id") == "c-2" for e in v3["entries"]))
ends = [e for e in v3["entries"] if e["kind"] == "end"]
check("it ends with an end entry carrying the state and counts",
      ends and ends[-1]["state"] == "done" and ends[-1]["steps"] == 2 and ends[-1]["tokens"] > 0,
      ends)
check("the window now says it is no longer live (Batch D: idle, on the team)",
      v3["live"] is False and v3["state"] == "idle")

# ══ 4. one id from live to finished ═════════════════════════════════════════════════
print("\n=== 4. the card keeps its id ===")
rows = w._panel_agents(w.chats["chats"][cid])
row = next((r for r in (w.chats["chats"][cid].get("agents") or []) if r.get("job") == job.id), {})
check("*** the finished row's id is the live card's id (the uid) ***", row.get("id") == uid, row)
check("the panel lists it under that id, no longer live",
      any(r["id"] == uid and not r.get("live") for r in rows), rows)
check("the row names its transcript", row.get("transcript") == job.transcript, row)
check("and records tokens and the (team) name", row.get("tokens", 0) > 0 and
      row.get("name") == job.name and job.name in app.AGENT_NAMES, row.get("name"))
# H1: the folder is the team name's; it is tied to the uid by the record inside it
check("the workspace is the team name's folder, owned by the same uid",
      str(row.get("workspace", "")).endswith(job.name) and
      app.agent_ws_owner(row.get("workspace", "")) == uid, row.get("workspace"))
rep = w._panel_agent_report(cid, uid)
check("the report is fetchable by the same id", rep.get("ok") and "FINAL-REPORT" in rep.get("report", ""),
      rep)

# ══ 5. after a restart ═══════════════════════════════════════════════════════════════
print("\n=== 5. a transcript is viewable after restart ===")
p = app.agent_transcript_path(job.transcript)
check("the transcript file exists", p is not None and p.is_file(), p)
lines = p.read_text(encoding="utf-8").splitlines() if p and p.is_file() else []
parsed = []
for ln in lines:
    try:
        parsed.append(json.loads(ln))
    except Exception:
        parsed.append(None)
check("every line is JSON", lines and all(isinstance(x, dict) for x in parsed), lines[:2])
check("the file holds the whole record, in order",
      [x["seq"] for x in parsed] == list(range(1, job.log_seq + 1)), [x["seq"] for x in parsed][:5])
app.save_chats(w.chats)
w._agent_jobs = {}                                   # the runtime registry dies with the app
w.chats = app.load_chats()
v5 = w._panel_agent_transcript(cid, uid, 0)
k5 = [e["kind"] for e in v5["entries"]]
check("*** after the restart the window still shows the transcript ***",
      v5["ok"] and k5[:2] == ["brief", "task"] and "end" in k5, (v5.get("note"), k5))
check("*** including the tool call and its result ***",
      any(e["kind"] == "call" and e.get("id") == "c-1" for e in v5["entries"]) and
      any(e["kind"] == "result" and e.get("id") == "c-1" for e in v5["entries"]))
check("it is not live", v5["live"] is False)
v5b = w._panel_agent_transcript(cid, uid, v5["next"])
check("a delta poll on a stored transcript brings nothing", v5b["entries"] == [] and not v5b["changed"])
w.chats["chats"][cid]["agents"].append({"id": "oldrun01", "task": "old", "state": "ok"})
check("a run from before transcripts existed says so",
      "before transcripts existed" in w._panel_agent_transcript(cid, "oldrun01", 0)["note"])
w.chats["chats"][cid]["agents"].append({"id": "evil0001", "task": "x", "state": "ok",
                                        "transcript": "..\\..\\deskpilot_settings.json"})
ev = w._panel_agent_transcript(cid, "evil0001", 0)
check("*** a crafted transcript name in a row reads nothing ***",
      ev["entries"] == [] and ev["ok"] is False, ev)

# ══ 6. containment ═══════════════════════════════════════════════════════════════════
print("\n=== 6. contained to its conversation ===")
other = new_chat("other")
check("another chat cannot read it by id",
      w._panel_agent_transcript(other, uid, 0)["entries"] == [])
use(Client(lambda kw, n: resp("quick", None, USAGE)))
as_lead(cid)
jl = hire("Quick one.")
wait_until(lambda: jl.state in app.AGENT_TERMINAL, 30)
d = w._panel_agent_transcript(other, jl.uid, 0)
check("nor a live/registered agent of another chat", d["ok"] is False and "another" in d["note"], d)
check("the bridge exposes it", callable(getattr(web_main.Api, "panel_agent_transcript", None)))

# ══ 7. pruning ═══════════════════════════════════════════════════════════════════════
print("\n=== 7. pruning ===")
for i in range(6):
    dd = AGROOT / ("ws%02d" % i)
    dd.mkdir(parents=True, exist_ok=True)
    time.sleep(0.02)
app.prune_agent_workspaces(keep=1)
check("*** workspace pruning never deletes the transcript folder ***",
      (AGROOT / app.AGENT_TRANSCRIPT_DIR).is_dir() and p.is_file())
other_t = app.agent_transcript_path(jl.transcript)
check("both chats have a transcript file", p.is_file() and other_t.is_file())
n = app.prune_agent_transcripts(chat_id=cid)
check("pruning one chat removes ITS transcripts", n >= 1 and not p.is_file(), n)
check("including every other agent that chat hired", not other_t.is_file())
# a third chat's file survives a chat prune of cid
keep_name = app.agent_transcript_name("c99_keep", "abcdef012345")
kp = app.agent_transcript_path(keep_name)
kp.write_text('{"seq": 1, "kind": "task"}\n', encoding="utf-8")
app.prune_agent_transcripts(chat_id=cid)
check("another chat's transcript survives", kp.is_file())
# deleting a chat detaches a running agent from its transcript before deleting it
gate7 = threading.Event()
use(Client(lambda kw, n: (gate7.wait(10), resp("late", None, USAGE))[1]))
cid7 = new_chat("doomed")
as_lead(cid7)
j7 = hire("Long one.")
p7 = app.agent_transcript_path(j7.transcript)
wait_until(lambda: p7.is_file(), 10)
w._agent_reap_all(cid7, "its conversation was deleted")
app.prune_agent_transcripts(chat_id=cid7)
gate7.set()
wait_until(lambda: j7.state in app.AGENT_TERMINAL, 30)
check("*** a reaped agent's end entry does not recreate the deleted file ***", not p7.is_file())
import inspect                                                   # noqa: E402
check("delete_chat prunes the chat's transcripts",
      "prune_agent_transcripts(chat_id=cid)" in inspect.getsource(app.DeskpilotApp.delete_chat))
check("finishing an agent prunes the global tail",
      "self._agent_prune()" in inspect.getsource(app.DeskpilotApp._agent_finish) and
      "prune_agent_transcripts()" in inspect.getsource(app.DeskpilotApp._agent_prune))

# ══ 8. the page ══════════════════════════════════════════════════════════════════════
print("\n=== 8. the page ===")
ui = (HERE / "web_ui.html").read_text(encoding="utf-8")
check("the page fetches the transcript as a delta",
      'call("panel_agent_transcript", id, L.next || 0)' in ui)
check("*** it repaints only on change ***",
      "if (r.changed || !wasLoaded || wasState !== L.state || wasLive !== L.live || pendChanged "
      "|| revChanged)" in " ".join(ui.split()))          # H6: or its review changed
check("it polls only while the agents tab shows an open card that is live or under review (H6)",
      '(S.panel_tab || "") === "agents" && (L.live || agentRowLive(L.id) || agentReviewing(L)) '
      '&& !panelAgentBusy' in " ".join(ui.split()))
check("a chat switch drops the open transcript", "panelAgentLog = null; agentStop();" in ui)
check("drawer clicks stay in the transcript", 'e.target.closest(".alog")' in ui)
check("the page trims to the same tail as the app", "AGENT_VIEW_KEEP = %d" % app.AGENT_VIEW_KEEP in ui)

print("\n%d passed, %d failed" % (ok, fail))
if not fail:
    print("AGENTS TRANSCRIPT (C) OK  %d passed, 0 failed" % ok)
sys.exit(1 if fail else 0)
