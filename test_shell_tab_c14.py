# -*- coding: utf-8 -*-
r"""C14: the Shell tab as a command log (Quecto's ProcessesView, read-only half).

WHAT THIS IS. A read-only log of every tool call in the conversation, rebuilt from the transcript
that is already persisted - so it survives a restart, which a live process registry cannot.

Batch 10 shipped the live half (A4) and renders it ABOVE this log in the same tab, from a
different chrome key. This suite still owns only the log; test_background_render_b10.py
owns the live cards. What stays pinned here is that the tab describes itself honestly.

THE DEPENDENCY THAT HAD TO BE PROVEN FIRST. A tool message stores only the RESULT. The COMMAND lives
on the assistant message's tool_calls entry, so the whole feature rests on pairing them by
tool_call_id and on tool_calls surviving save_chats -> load_chats. That was measured before writing
any UI (tool_calls keeps id / function.name / function.arguments across a real round trip), and it is
asserted here too, because if it ever stopped surviving the tab would silently show empty commands.

WHAT IS DELIBERATELY ABSENT: durations. Nothing in this app persists how long a tool took - the
"Thought for Xs" string is stamped into Tk text for REASONING and never stored - so there is no
elapsed column. A column of zeros would be a lie in a UI, and Quecto's view does show run times, so
the temptation is real.

TWO THINGS THIS SUITE WAS WRITTEN TO CATCH IN ITS OWN CODE, because both bit earlier suites in this
programme: invented names (PANEL_DIFF_MAX and watchChat() were both written from reflex and would
have been runtime errors node --check cannot see), and vacuous browser checks (the harness records
calls as [name, ARGS_ARRAY], so arguments are c[1][i]).
"""
import io
import json
import os
import pathlib
import sys
import tempfile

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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="c14_"))
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                        # noqa: E402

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

import web_main                                               # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== construction ===")
try:
    w = web_main.WebApp()
    built = True
except Exception:
    import traceback
    traceback.print_exc()
    built, w = False, None
check("WebApp() built headlessly", built)
if not built:
    print("\nCANNOT CONTINUE WITHOUT AN APP")
    sys.exit(1)
api = web_main.Api(w)
ROWS_MAX = app.DeskpilotApp.SHELL_ROWS_MAX


def install(messages, cid="c14", checkpoints=None):
    chat = {"title": "shell probe", "created": "now", "project": None, "thinking": "",
            "temperature": "", "checkpoints": checkpoints or [],
            "chat_studio_mode": "off", "messages": messages}
    w.chats["chats"][cid] = chat
    if cid not in w.chats["order"]:
        w.chats["order"].insert(0, cid)
    w.current_chat_id = cid
    w._busy = False
    return chat


def call_pair(tid, command, result):
    """The real shape: an assistant row announcing, a tool row answering."""
    return [
        {"role": "assistant", "content": "running it",
         "tool_calls": [{"id": tid, "type": "function",
                         "function": {"name": "run_shell",
                                      "arguments": json.dumps({"command": command})}}]},
        {"role": "tool", "tool_call_id": tid, "name": "run_shell", "content": result},
    ]


print("\n=== 1. the pairing the whole feature rests on ===")
install(call_pair("t1", "dir /b", "deskpilot.py\nweb_main.py"))
rows = w._panel_shell(w.current_chat())
check("one row per tool result", len(rows) == 1, str(rows))
check("the tool name is carried", rows and rows[0]["name"] == "run_shell", str(rows[:1]))
check("THE COMMAND is recovered from the announcing row",
      rows and "dir /b" in rows[0]["args"], str(rows[:1]))
check("a successful call is state ok", rows and rows[0]["state"] == "ok", str(rows[:1]))
check("the full length is reported even though the preview is short",
      rows and rows[0]["chars"] == len("deskpilot.py\nweb_main.py"), str(rows[:1]))

print("\n=== 2. failure detection uses the app's own convention ===")
install(call_pair("t2", "py -3 nope.py", "ERROR: file not found"))
rows = w._panel_shell(w.current_chat())
check("an ERROR: result is state error", rows and rows[0]["state"] == "error", str(rows[:1]))
install(call_pair("t3", "ls", "Errors: 0"))
rows = w._panel_shell(w.current_chat())
check("a result merely MENTIONING errors is not an error",
      rows and rows[0]["state"] == "ok", str(rows[:1]))
install(call_pair("t4", "x", "  ERROR: leading space still counts"))
rows = w._panel_shell(w.current_chat())
check("leading whitespace does not hide the prefix",
      rows and rows[0]["state"] == "error", str(rows[:1]))

print("\n=== 3. order, cap, and preview bounds ===")
msgs = [{"role": "user", "content": "go"}]
for i in range(80):
    msgs += call_pair("c%d" % i, "echo %d" % i, "out %d" % i)
install(msgs)
rows = w._panel_shell(w.current_chat())
check("capped at SHELL_ROWS_MAX (%d)" % ROWS_MAX, len(rows) == ROWS_MAX, len(rows))
check("newest first (the log reads like a terminal)",
      rows and "echo 79" in rows[0]["args"], str(rows[0]["args"])[:80])
check("the oldest calls are the ones dropped",
      not any("echo 0\"" in r["args"] for r in rows)
      and any("echo 79" in r["args"] for r in rows))
long_cmd = "py -3 -c " + ("A" * 900)
install(call_pair("t5", long_cmd, "B" * 5000))
rows = w._panel_shell(w.current_chat())
check("a long command is previewed, not streamed whole",
      rows and len(rows[0]["args"]) <= app.DeskpilotApp.SHELL_PREVIEW_CHARS + 1,
      len(rows[0]["args"]) if rows else None)
check("and a long result is previewed too",
      rows and len(rows[0]["preview"]) <= app.DeskpilotApp.SHELL_PREVIEW_CHARS + 1
      and rows[0]["chars"] == 5000, str(rows[:1]))

print("\n=== 3b. the POSITIVE direction: real durations and exit codes must appear ===")
# Everything else in this file asserts that ABSENT data shows nothing, which would also pass on a
# build where the feature never worked at all. The present-data path is asserted here.
msgs = [{"role": "user", "content": "go"}]
msgs += [{"role": "assistant", "content": "running", "tool_calls": [
    {"id": "d2", "type": "function", "function": {"name": "run_shell",
     "arguments": json.dumps({"command": "make web"})}}]},
    {"role": "tool", "tool_call_id": "d2", "name": "run_shell", "content": "built\n",
     "dur": 27.4}]
install(msgs)
rows = w._panel_shell(w.current_chat())
check("the duration survives into the row", rows[0]["dur"] == 27.4, str(rows[0]))
check("a clean run_shell result is exit 0 (that tool returns bare output when rc == 0)",
      rows[0]["rc"] == 0, str(rows[0]))
full = w._panel_shell_output("c14", rows[0]["idx"])
check("the detail view carries both", full.get("dur") == 27.4 and full.get("rc") == 0,
      str(full)[:200])
install([{"role": "user", "content": "go"}] + call_pair(
    "d1", "go test -race ./...", "ok  pkg/agent  1.412s\n[exit code 2]"))
rows = w._panel_shell(w.current_chat())
check("a trailing [exit code N] marker is read as the real code",
      rows[0]["rc"] == 2, str(rows[0]))

# A NON-shell tool has no exit status at all. Inferring 0 there is the fabrication the conservative
# rule exists to prevent, so this is the most important case in the section.
install([{"role": "user", "content": "go"},
         {"role": "assistant", "content": "reading", "tool_calls": [
             {"id": "d3", "type": "function",
              "function": {"name": "read_local_file",
                           "arguments": json.dumps({"path": "a.py"})}}]},
         {"role": "tool", "tool_call_id": "d3", "name": "read_local_file",
          "content": "print('hi')\n", "dur": 0.2}])
rows = w._panel_shell(w.current_chat())
check("a non-shell tool gets NO exit code, not even 0", rows[0]["rc"] is None, str(rows[0]))
check("but its duration is still real", rows[0]["dur"] == 0.2, str(rows[0]))
install([{"role": "user", "content": "go"},
         {"role": "assistant", "content": "x", "tool_calls": [
             {"id": "d4", "type": "function",
              "function": {"name": "run_shell",
                           "arguments": json.dumps({"command": "bad"})}}]},
         {"role": "tool", "tool_call_id": "d4", "name": "run_shell",
          "content": "ERROR: command failed"}])
rows = w._panel_shell(w.current_chat())
check("an ERROR: run_shell result is NOT inferred as exit 0",
      rows[0]["rc"] is None, str(rows[0]))
check("and the card still marks it failed", rows[0]["state"] == "error", str(rows[0]))

print("\n=== 3c. the exit-code reader, directly ===")
for name, content, want in [
    ("run_shell", "output\n[exit code 1]", 1),
    ("run_shell", "output\n[exit code -1]", -1),
    ("run_shell", "clean output", 0),
    ("run_shell", "ERROR: boom", None),
    ("read_local_file", "file contents", None),
    ("any_tool", "text\n[exit code 7]", 7),   # a marker is a marker, whoever wrote it
    ("run_shell", "", 0),
    ("run_shell", None, 0),
]:
    got = app.DeskpilotApp._tool_exit_code(name, content)
    check("_tool_exit_code(%s, %r) -> %r" % (name, (content or "")[:18], want), got == want,
          "got %r" % got)

print("\n=== 3d. `dur` must never reach the server ===")
# It is a NEW app-local key on a role=="tool" message. Strict OpenAI-compatible servers reject
# unknown fields, which is the whole reason APP_LOCAL_MSG_KEYS exists - but that constant was written
# for USER-message stamps, so its coverage of tool rows is assumed unless proven.
strip = app._prepare_request_messages([
    {"role": "system", "content": "s"},
    {"role": "user", "content": "hi", "ts": "x", "dur": 1.0},
    {"role": "assistant", "content": "run", "finish_reason": "tool_calls",
     "tool_calls": [{"id": "t1", "type": "function",
                     "function": {"name": "run_shell", "arguments": "{}"}}]},
    {"role": "tool", "tool_call_id": "t1", "name": "run_shell", "content": "out", "dur": 2.5},
])
_t = [x for x in strip if x.get("role") == "tool"][0]
_u = [x for x in strip if x.get("role") == "user"][0]
_a = [x for x in strip if x.get("role") == "assistant"][0]
check("the tool row goes out WITHOUT dur", "dur" not in _t, sorted(_t))
check("the user row goes out without ts/dur", not ({"ts", "dur"} & set(_u)), sorted(_u))
check("the assistant row goes out without finish_reason", "finish_reason" not in _a, sorted(_a))
check("tool_calls still survive", bool(_a.get("tool_calls")), sorted(_a))

print("\n=== 4. what happens when the announcing row is gone ===")
# A compaction can fold the assistant message away while keeping the reply. The tool row still
# carries `name`, so the card must fall back to it rather than render a nameless command.
install([{"role": "user", "content": "go"},
         {"role": "tool", "tool_call_id": "orphan", "name": "read_local_file",
          "content": "contents"}])
rows = w._panel_shell(w.current_chat())
check("an orphaned tool row still names its tool",
      rows and rows[0]["name"] == "read_local_file", str(rows[:1]))
check("and shows no invented command", rows and rows[0]["args"] == "", str(rows[:1]))

print("\n=== 5. hostile rows must not raise (the panel is rebuilt on every repaint) ===")
install([{"role": "user", "content": "go"},
         "not-a-dict",
         {"role": "tool"},                                     # no id, no name, no content
         {"role": "tool", "tool_call_id": None, "name": None, "content": None},
         {"role": "tool", "tool_call_id": "m", "name": "x",
          "content": [{"type": "text", "text": "multimodal result"}]},
         {"role": "assistant", "content": "bad calls", "tool_calls": "not-a-list"},
         {"role": "tool", "tool_call_id": "z", "name": "y", "content": "ok"}])
try:
    rows = w._panel_shell(w.current_chat())
    crashed = None
except Exception as e:
    rows, crashed = [], e
check("a corrupt transcript does not raise", crashed is None, repr(crashed))
check("and every row is a dict with the expected keys",
      bool(rows) and all(set(("idx", "name", "args", "state", "preview", "chars"))
                         <= set(r.keys()) for r in rows), str(rows[:2]))
check("a non-string result is serialised, not crashed",
      any("multimodal result" in r["preview"] for r in rows), str(rows)[:200])

print("\n=== 6. it survives a real save -> load round trip ===")
# install() returns the CHAT DICT, not the id - taking its return value as a key would raise.
install(call_pair("rt1", "ipconfig", "Windows IP config"), cid="c14rt")
app.save_chats(w.chats)
w.chats = app.load_chats()
rows = w._panel_shell(w.chats["chats"]["c14rt"])
check("the command is still recoverable after a restart",
      rows and "ipconfig" in rows[0]["args"], str(rows[:1]))

print("\n=== 7. fetching one command's full output ===")
install(call_pair("o1", "dir /b", "line1\nline2\n" + ("z" * 9000)))
rows = w._panel_shell(w.current_chat())
idx = rows[0]["idx"]
full = w._panel_shell_output("c14", idx)
check("ok", full.get("ok") is True, str(full)[:200])
check("the full output comes back, not the preview",
      len(full.get("output") or "") > 500, len(full.get("output") or ""))
check("capped at DIFF_MAX_CHARS with the flag set",
      len(full.get("output") or "") == app.DIFF_MAX_CHARS and full.get("truncated") is True,
      "%d truncated=%s" % (len(full.get("output") or ""), full.get("truncated")))
check("the command is re-derived for the detail view",
      "dir /b" in (full.get("args") or ""), str(full.get("args"))[:80])
check("state is carried into the detail", full.get("state") == "ok", str(full.get("state")))
check("a stale index says so instead of showing the wrong command",
      w._panel_shell_output("c14", 9999).get("ok") is False
      and "no longer" in w._panel_shell_output("c14", 9999).get("note", ""),
      str(w._panel_shell_output("c14", 9999)))
check("an index pointing at a non-tool row is refused",
      w._panel_shell_output("c14", 0).get("ok") is False,
      str(w._panel_shell_output("c14", 0)))
for bad in (None, "x", [], ""):
    r = w._panel_shell_output("c14", bad)
    check("an unusable index %r is refused, not a traceback" % (bad,),
          r.get("ok") is False, str(r)[:120])
# 1.5 is NOT refused: int() coerces it, which is the right behaviour for a JSON number that
# arrived as a float. Asserting refusal here would have failed on correct code.
check("a float index is coerced rather than refused",
      w._panel_shell_output("c14", 1.0).get("ok") is True,
      str(w._panel_shell_output("c14", 1.0))[:120])
check("an unknown chat id is refused", w._panel_shell_output("nope", 0).get("ok") is False)

print("\n=== 8. the bridge ===")
install(call_pair("b1", "whoami", "shuhdonk"))
st = api.state()
check("chrome carries panel_shell", "panel_shell" in st, sorted(st)[:8])
check("with the recovered command",
      st.get("panel_shell") and "whoami" in st["panel_shell"][0]["args"],
      str(st.get("panel_shell"))[:200])
check("rows carry no output bodies (chrome is pushed on every repaint)",
      all("output" not in r for r in (st.get("panel_shell") or [])),
      str(st.get("panel_shell"))[:200])
d = api.panel_shell_output(st["panel_shell"][0]["idx"])
check("the on-click fetch returns the output", d.get("ok") is True
      and "shuhdonk" in (d.get("output") or ""), str(d)[:200])
check("chrome stays JSON-serialisable",
      json.dumps(st) is not None)

print("\n=== 9. cost bound: chrome must not carry whole tool outputs ===")
big = [{"role": "user", "content": "go"}]
for i in range(ROWS_MAX):
    big += call_pair("k%d" % i, "cmd %d" % i, "Q" * 40000)
install(big)
payload = len(json.dumps(w._panel_shell(w.current_chat())))
check("a full log of huge outputs stays small in chrome (%d B)" % payload,
      payload < 120000, payload)

os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the Shell tab's rendering is UNVERIFIED. ***")
    print("SHELL TAB OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1)


def doc(chrome=None):
    c = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                    "selected": True},
                   {"id": "a2", "title": "U", "msgs": 1, "project": "", "running": False,
                    "selected": False}],
         "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
         "version": "test", "ctx_pct": 12, "ctx_used": 1200, "ctx_window": 10000,
         "ctx_text": "1.2k / 10k", "msgs": 4, "status": "", "speed": "", "tps": "",
         "ttft": "", "thinking": "Default", "temperature": "0.7", "studio": "off",
         "prompt_on": True, "tools": [], "tools_off": False, "attachments": [], "mcp": [],
         "search_hits": [], "search_note": "", "search_q": "", "ui_font_size": 13,
         "chat_font_size": 13, "sidebar_collapsed": False, "panel_open": True,
         "panel_tab": "shell", "panel_width": 400, "panel_revertable": 0,
         "panel_files": [], "ctx_segments": {"total": 100, "tools": 40, "mcp": 0,
                                             "messages": 60},
         "panel_shell": [
             {"idx": 9, "name": "run_shell", "args": '{"command": "dir /b"}',
              "state": "ok", "preview": "deskpilot.py", "chars": 12},
             {"idx": 5, "name": "read_local_file", "args": '{"path": "a.py"}',
              "state": "error", "preview": "ERROR: nope", "chars": 11}]}
    c.update(chrome or {})
    return B.shell_doc(chrome=c)


print("\n=== browser: the tab is live, not a placeholder ===")
r = B.run_html(doc(), r"""
  const out = {};
  const $ = (i) => document.getElementById(i);
  /* Bare identifiers: a top-level `let` is NOT a property of window (classic script), so
     window.panelShellSel would read undefined and the checks would pass vacuously. */

  const shellBtn = document.querySelector('#panelTabs .p-tab[data-tab="shell"]');
  out.tabExists = !!shellBtn;
  out.tabIsLive = !!shellBtn && !shellBtn.classList.contains("soon");
  /* The tooltip must describe what the tab ACTUALLY does. This check used to REQUIRE the words
     "batch 10", which was honest while live shells were unbuilt and became false the moment
     they shipped - the same mistake as pinning an absolute array position. So: it must say it
     is the activity, it must mention background commands, and it must NOT promise a future batch. */
  out.tabTitleIsHonest = /^Activity:/.test(shellBtn.title)
                       && /background/i.test(shellBtn.title)
                       && !/batch\s*\d/.test(shellBtn.title);
  out.badgeShown = !$("cShell").classList.contains("hidden");
  out.badgeCount = $("cShell").textContent;

  openPanelTab("shell");
  const body = $("panelBody");
  const cards = [...body.querySelectorAll(".p-card")];
  out.cardsRendered = cards.length;
  out.notAPlaceholder = !/scheduled for/.test(body.textContent);
  out.newestFirst = cards.length === 2 && cards[0].dataset.idx === "9";
  /* Restyled to the owner's screenshot: the COMMAND is the card heading (.scmd), the meta line is
     .ssub, and the exit status is .xpill. The old .p-nm/.p-state/.p-args hooks are gone from this
     tab; each assertion below keeps its meaning on the new markup. */
  out.commandsShown = cards.map(c => c.querySelector(".scmd").textContent);
  out.subsShown = cards.map(c => c.querySelector(".ssub").textContent);
  out.pills = [...body.querySelectorAll(".xpill")].map(e => e.className + "=" + e.textContent);
  const err = body.querySelectorAll(".scard.bad")[0];
  /* Compare against the PALETTE via throwaway spans, never an rgb() typed from memory (that is how
     a check fails on correct code) and never against each other's measurement (circular). */
  const ref = (tok) => { const s = document.createElement("span");
                         s.style.color = "var(" + tok + ")";
                         s.style.display = "none";
                         document.body.appendChild(s);
                         const c = getComputedStyle(s).color;
                         s.remove(); return c; };
  const DANGER = ref("--danger"), SUCCESS = ref("--success");
  out.failedCardMarked = !!err;
  out.failEdgeIsDanger = !!err
      && getComputedStyle(err).borderLeftColor === DANGER;
  out.charsShown = /out/.test(body.textContent);
  /* No duration is known for these fixture rows (no `dur` key), so the card must say nothing rather
     than invent "Ran 0s". */
  out.noInventedDuration = !/Ran /.test(body.textContent);
  out.noInventedExit = ![...body.querySelectorAll(".xpill")].some(e => /Exit/.test(e.textContent));
  out.outputNotPreloaded = !body.querySelector(".sterm");

  /* Click a card: the output is fetched on demand through the bridge. */
  window.__dpResponses = window.__dpResponses || {};
  window.__dpResponses.panel_shell_output = {ok: true, name: "run_shell",
      args: '{"command": "dir /b"}', state: "ok",
      output: "deskpilot.py\nweb_main.py", truncated: false};
  window.__calls = [];
  cards[0].click();
  /* Read the loading state SYNCHRONOUSLY, in the same tick as the click. The stub bridge resolves
     in a microtask, so by the next 40 ms step it is already replaced by the payload - asserting it
     later is a race that fails on correct code. renderPanelBody() runs synchronously inside the
     click handler, so this is the one moment the transient state is observable. */
  const loadingShownNow = /Loading output/.test($("panelBody").textContent);
  const steps = [];
  steps.push(() => {
    out.fetchRequested = (window.__calls || []).filter(
        c => c[0] === "panel_shell_output").map(c => c[1][0]);
    out.loadingShown = loadingShownNow;
  });
  steps.push(() => {
    const b = $("panelBody");
    const pre = b.querySelector(".sterm");
    out.outputRendered = !!pre && /deskpilot\.py/.test(pre.textContent);
    /* The command is echoed after a prompt line, which is the whole point of the
       screenshot: read it as if you had typed it. */
    out.promptLineShown = !!pre && /^\$ /.test(pre.textContent);
    out.selectedCard = b.querySelectorAll(".p-card.sel").length === 1;
    out.stillNoPlaceholder = !/scheduled for/.test(b.textContent);
    const cs = pre ? getComputedStyle(pre) : null;
    out.outputWraps = cs ? cs.whiteSpace : "no pre";
    out.copyWired = !!b.querySelector(".scopy");
    /* ── PLACEMENT: the output belongs under the command it explains. ──
       The fixture has two cards (idx 9 then idx 5) and idx 9 was clicked, so the detail must sit
       BETWEEN them. Asserting the DOM order is the only way to catch the old behaviour, where the
       detail was appended after the whole list and the answer for the first command appeared below
       the last one. compareDocumentPosition, not an index guess, so the check cannot drift with
       unrelated markup. */
    const det = b.querySelector(".sdetail");
    const sel = b.querySelector(".p-card.sel");
    const later = b.querySelector('.p-card[data-idx="5"]');
    out.detailCount = b.querySelectorAll(".sdetail").length;
    out.detailIsRightAfterItsCard = !!det && !!sel && det.previousElementSibling === sel;
    out.detailIsNotAfterLaterCard = !!det && !!later && !!(
        det.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
    /* Sibling, not child: .p-card is the click target, so a nested output would re-fetch (and wipe)
       itself the moment the user selected a line of text in it. */
    out.detailIsNotInsideCard = !!det && !det.closest(".p-card");
    /* And the pixels must agree with the DOM: the output's top edge sits below the clicked card's
       top edge and above the next card's. */
    out.detailIsVisuallyBetween = !!det && !!later &&
        det.getBoundingClientRect().top > sel.getBoundingClientRect().top &&
        det.getBoundingClientRect().top < later.getBoundingClientRect().top;
  });
  steps.push(() => {
    /* A stale index must say so, not show the previous command's text. */
    window.__dpResponses.panel_shell_output =
        {ok: false, name: "", args: "", state: "error", output: "",
         note: "that entry is no longer in this conversation"};
    document.querySelector('.p-card[data-idx="5"]').click();
  });
  steps.push(() => {
    out.staleSaysSo = /no longer in this conversation/.test($("panelBody").textContent);
    out.staleHidesOutput = !$("panelBody").querySelector(".sterm");
  });
  steps.push(() => {
    /* Files cards and Shell cards share .p-card. Dispatch is on the ATTRIBUTE, so a Files card
       must still fetch a DIFF and not a command output. */
    S.panel_files = [{turn_id: "t9", path: "C:/x/a.py", name: "a.py", dir: "C:/x",
                      state: "modified", now_bytes: 2048, turn_ts: "2026-11-10T12:00:00"}];
    S.panel_tab = "files";
    renderPanelBody();
    window.__calls = [];
    $("panelBody").querySelector(".p-card").click();
  });
  steps.push(() => {
    const names = (window.__calls || []).map(c => c[0]);
    out.filesCardFetchesDiff = names.indexOf("panel_diff") >= 0
                            && names.indexOf("panel_shell_output") < 0;
  });
  steps.push(() => {
    /* A selection whose card no longer exists must still ANSWER. C10's edit+resend rewinds the
       message list, so a staged idx can vanish between the click and the repaint; if the detail is
       only rendered when a card matches, the user's note disappears and the click looks broken. */
    openPanelTab("shell");
    panelShellSel = {idx: 999};        // no card carries this idx
    panelShellOut = {ok: false, name: "", args: "", state: "error", output: "",
                     note: "that entry is no longer in this conversation"};
    renderPanelBody();
  });
  steps.push(() => {
    const b = $("panelBody");
    out.orphanStillAnswers = /no longer in this conversation/.test(b.textContent);
    out.orphanIsOneBlock = b.querySelectorAll(".sdetail").length === 1;
  });
  steps.push(() => {
    /* Switching chats must drop a staged output: its idx indexes the OTHER chat's list. */
    /* openPanelTab, not `S.panel_tab = ...`: the previous step left panelBody showing the FILES
       tab, so querying .p-card[data-idx] without re-rendering found nothing and threw - inside a
       setTimeout callback, which does NOT reject the promise, so the chain hung and the harness
       reported "no result" rather than the actual error. */
    openPanelTab("shell");
    window.__dpResponses.panel_shell_output = {ok: true, name: "run_shell", args: "",
                                               state: "ok", output: "SECRET-OUTPUT",
                                               truncated: false};
    document.querySelector('.p-card[data-idx="9"]').click();
  });
  steps.push(() => {
    out.stagedBeforeSwitch = /SECRET-OUTPUT/.test($("panelBody").textContent);
    S.current = "a2";
    renderChrome();
  });
  steps.push(() => {
    out.switchClearedOutput = !/SECRET-OUTPUT/.test($("panelBody").textContent);
    out.switchKeptTheTab = (S.panel_tab || "") === "shell";
  });
  steps.push(() => {
    /* What this step actually guards: switching tabs must not leave the previous tab's
       fetched detail on screen. Agents is live as of batch 8, so it now asserts the new
       truth (its own empty state) AND the old one (no leaked shell output). */
    openPanelTab("agents");
    out.agentsShowsOwnEmptyState = /No subagents have run/.test($("panelBody").textContent);
    out.agentsLeakedNoShellOutput = !/SECRET-OUTPUT/.test($("panelBody").textContent);
    /* And an empty log must explain itself rather than show nothing. */
    openPanelTab("shell");
    S.panel_shell = [];
    panelSig = "";
    renderPanel();
    out.emptyExplains = /Nothing yet/.test($("panelBody").textContent);
  });
  /* Catch PER STEP. A throw inside a setTimeout callback does not reject the promise (the executor
     already returned), so one broken step hangs the whole chain and the harness can only say "the
     page never wrote a result" - which cost a debugging cycle. Reported as data instead. */
  out.__stepErrors = [];
  return steps.reduce((p, fn, i) => p.then(() => new Promise(
      res => setTimeout(() => {
        try { fn(); } catch (e) { out.__stepErrors.push(i + ": " + String(e)); }
        res();
      }, 40))), Promise.resolve()).then(() => out);
""")

print()
for k, want, why in [
    ("tabExists", True, "the tab must be there"),
    ("tabIsLive", True, "it must not be dimmed as unbuilt"),
    ("tabTitleIsHonest", True, "the tooltip must describe the tab as it now behaves, and promise no future batch"),
    ("badgeShown", False, "finished commands light no badge (v1.2.149)"),
    ("cardsRendered", 2, "one card per logged call"),
    ("notAPlaceholder", True, "the shell tab must render, not defer"),
    ("newestFirst", True, "a terminal reads newest at the bottom; the log leads with the latest"),
    ("commandsShown", ['{"command": "dir /b"}', '{"path": "a.py"}'],
     "the heading IS the command, taken from the announcing tool_call"),
    ("charsShown", True, "the result size is shown so a big one is visible"),
    ("noInventedDuration", True, "no `dur` on these rows, so showing one would be a lie"),
    ("noInventedExit", True, "no known exit code, so no pill - a fabricated Exit 0 is worse"),
    ("outputNotPreloaded", True, "bodies are fetched on click, never per push"),
    ("failedCardMarked", True, "a failed call must be visible without reading the text"),
    ("failEdgeIsDanger", True, "and it must paint with --danger"),
    ("fetchRequested", [9], "clicking card idx 9 asks for exactly that entry"),
    ("loadingShown", True, "the fetch is async, so say so"),
    ("outputRendered", True, "the fetched output is shown"),
    ("promptLineShown", True, "the command is echoed after a $ prompt, like a terminal"),
    ("copyWired", True, "the detail offers copy, and it is reachable from the click handler"),
    ("selectedCard", True, "the clicked card is marked"),
    ("detailCount", 1, "exactly one open output, wherever it is placed"),
    ("detailIsRightAfterItsCard", True,
     "the output sits immediately under the command it explains, not at the foot of the list"),
    ("detailIsNotAfterLaterCard", True,
     "a card clicked at the TOP of the list must not have its answer below the LAST card"),
    ("detailIsNotInsideCard", True,
     "sibling not child: nested output would re-fetch and wipe itself when text is selected in it"),
    ("detailIsVisuallyBetween", True, "the pixels agree: the output renders between the two cards"),
    ("orphanStillAnswers", True,
     "a selection whose card vanished must still explain itself, not silently do nothing"),
    ("orphanIsOneBlock", True, "and it renders once, not twice"),
    ("outputWraps", "pre-wrap", "a stack trace must not need a horizontal scrollbar"),
    ("staleSaysSo", True, "a moved index explains itself"),
    ("staleHidesOutput", True, "and does not leave the old output on screen"),
    ("filesCardFetchesDiff", True, "dispatch is by attribute, so Files still fetches diffs"),
    ("stagedBeforeSwitch", True, "setup for the chat-switch check"),
    ("switchClearedOutput", True, "an idx belongs to the chat it came from"),
    ("switchKeptTheTab", True, "switching chats must not change which tab is open"),
    ("agentsShowsOwnEmptyState", True, "Agents is live as of batch 8 and shows its own empty state"),
    ("agentsLeakedNoShellOutput", True, "switching tabs must not leave the shell's fetched output on screen"),
    ("emptyExplains", True, "an empty log explains itself rather than showing a blank pane"),
]:
    check(k, r.get(k) == want, "got %r  (%s)" % (r.get(k), why))
errs = r.get("__dpErrors") or []
check("no page errors", not errs, errs[:4])
check("no browser step threw", not r.get("__stepErrors"), r.get("__stepErrors"))

print("\nSHELL TAB OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
