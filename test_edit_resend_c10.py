# -*- coding: utf-8 -*-
r"""C10: edit + resend the last message (Quecto's engine.go Resend / POST /api/resend).

THE TRAP THIS SUITE EXISTS FOR. Quecto truncates "the last user entry". DeskPilot's message list
also contains user-role entries the user never typed - the dangling-intent nudge, the DONE-marker
nudge, the compaction marker, the handoff marker, the omitted-history stub. They are role=="user"
because that is the only role a server accepts for them. So the literal port would rewind onto a
nudge and silently delete the user's real message underneath it, while reporting a successful edit.
Resendability is therefore a predicate over known constants, and the first section below tests each
synthetic shape individually rather than trusting one happy path.

THREE MORE THINGS QUECTO DOES NOT HAVE TO WORRY ABOUT AND WE DO:
  - a discarded reply may already have WRITTEN FILES. The rewind touches the transcript and
    deliberately NOT the disk, and the checkpoint manifests are KEPT so the panel's Revert still
    works. Quecto can discard freely; here that would leave the disk mutated while the transcript
    claimed the turn never happened.
  - a rewind at or below a compaction marker would orphan the summary, which describes messages
    about to stop existing. Refused, not repaired.
  - send_message() has five early returns before the rewind hook, so a staged resend must be
    cleared by the caller in a finally - otherwise the NEXT ordinary send rewinds the chat.

Opening the editor is read-only (Quecto truncates on submit; truncating on OPEN would make Escape
costly), so cancelling is free, and that is asserted too.

BROWSER HALF: window.prompt AND window.confirm are stubbed. Both are native dialogs, and under
--dump-dom there is no UI to dismiss them - Chromium hangs until the harness timeout and it looks
like an app bug (this exact thing cost a whole debugging cycle on C7). Both branches of each are
asserted, so the gates are tested rather than stepped over.
"""
import io
import json
import os
import pathlib
import sys
import tempfile
import time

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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="c10_"))
# LOCALAPPDATA is redirected for app isolation, but _browser.chrome_exe() resolves Chromium under
# it - so it is restored before the browser half, or the visual half would SKIP and still exit 0.
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                    # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                            # noqa: E402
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


def chat_with(messages, title="New Chat", checkpoints=None):
    """Install one chat and make it current. Built by hand so each test controls the exact list."""
    cid = "c10"
    w.chats["chats"][cid] = {"title": title, "messages": messages, "created": "now",
                             "project": None, "thinking": "", "temperature": "",
                             "checkpoints": checkpoints or [], "chat_studio_mode": "off"}
    if cid not in w.chats["order"]:
        w.chats["order"].insert(0, cid)
    w.current_chat_id = cid
    w._busy = False
    return cid


NUDGE = str(app.DANGLING_INTENT_NUDGE).strip()
MARKER = str(app.MARKER_NUDGE).strip()

print("\n=== 1. the predicate: which user-role entries are the USER's ===")
chat_with([
    {"role": "user", "content": "the real question"},
    {"role": "assistant", "content": "an answer"},
])
cases = [
    ("a plain user message", {"role": "user", "content": "hello"}, True),
    ("the dangling-intent nudge", {"role": "user", "content": NUDGE}, False),
    ("the DONE-marker nudge", {"role": "user", "content": MARKER}, False),
    ("the compaction marker", {"role": "user",
                               "content": app.COMPACTION_MARKER + " - summary of 9 messages]"}, False),
    ("the handoff marker", {"role": "user", "content": app.SESSION_HANDOFF_MARKER}, False),
    ("the omitted-history stub", {"role": "user",
                                  "content": "[Earlier conversation omitted for length]"}, False),
    ("an assistant message", {"role": "assistant", "content": "hi"}, False),
    ("a tool result", {"role": "tool", "content": "output"}, False),
    ("an empty user message", {"role": "user", "content": "   "}, False),
    ("a corrupt entry", "not-a-dict", False),
    ("multimodal user text", {"role": "user", "content": [
        {"type": "text", "text": "look at this"},
        {"type": "image_ref", "path": "shot.png"}]}, True),
]
for label, msg, want in cases:
    check("_is_editable_user_msg: %s" % label, w._is_editable_user_msg(msg) is want,
          "wanted %s" % want)

print("\n=== 2. the trap: a trailing nudge must not become the edit target ===")
# The exact shape the agentic loop leaves behind: the user's message, a reply that ended with a
# bare lead-in, and the nudge that rescued it. A naive "last role==user" picks the nudge.
msgs = [
    {"role": "user", "content": "write me a file"},          # 0  <- the real target
    {"role": "assistant", "content": "Sure, into a single command:"},
    {"role": "user", "content": NUDGE},                      # 2  <- role user, NOT the user's
    {"role": "assistant", "content": "```python\nprint(1)\n```"},
]
chat_with(list(msgs))
idx = w._resendable_user_index(w.current_chat())
check("the index skips the trailing nudge", idx == 0, "got %s" % idx)
check("and a naive last-role-user would have been wrong",
      max(i for i, mm in enumerate(msgs) if mm.get("role") == "user") == 2,
      "the trap is not real if this is False")

print("\n=== 3. edit_last_message: read-only, and it counts what a resend discards ===")
chat_with(list(msgs), title="Old Title")
r = w.edit_last_message()
check("ok", r.get("ok") is True, str(r))
check("the text is the user's own, not the nudge", r.get("text") == "write me a file",
      repr(r.get("text")))
check("index is the real message", r.get("index") == 0, str(r.get("index")))
check("discarded message count includes the whole tail",
      r["discarded"]["messages"] == 4, str(r["discarded"]))
chat_with([{"role": "user", "content": "go"},
           {"role": "assistant", "content": "x",
            "tool_calls": [{"id": "1", "function": {"name": "f", "arguments": "{}"}},
                           {"id": "2", "function": {"name": "g", "arguments": "{}"}}]},
           {"role": "tool", "content": "out"},
           {"role": "assistant", "content": "done"}])
r2 = w.edit_last_message()
check("tool calls in the discarded tail are counted (the warning needs a number)",
      r2["discarded"]["tool_calls"] == 2, str(r2["discarded"]))

print("\n=== 4. it is READ-ONLY: opening the editor destroys nothing ===")
before = json.dumps(w.current_chat()["messages"])
w.edit_last_message()
check("messages unchanged after offering the edit",
      json.dumps(w.current_chat()["messages"]) == before)
check("no rewind happened", len(w.current_chat()["messages"]) == 4)

print("\n=== 5. attachments come back instead of vanishing ===")
chat_with([{"role": "user", "content": [
    {"type": "text", "text": "what is in this screenshot"},
    {"type": "image_ref", "path": str(tmp / "shot.png")}]}])
r3 = w.edit_last_message()
check("text extracted from the multimodal part", r3.get("text") == "what is in this screenshot",
      repr(r3.get("text")))
check("the image is carried back to the composer", len(r3.get("attachments") or []) == 1,
      str(r3.get("attachments")))

print("\n=== 6. the refusals ===")
chat_with(list(msgs))
w._busy = True
rb = w.edit_last_message()
check("busy is refused (Quecto's ErrBusy)", rb.get("ok") is False and "running" in rb.get("note", ""),
      str(rb))
w._busy = False
chat_with([{"role": "user", "content": app.COMPACTION_MARKER + " - summary of 40 messages]"},
           {"role": "assistant", "content": "after"},
           {"role": "user", "content": "latest"},
           {"role": "assistant", "content": "reply"}])
rc = w.edit_last_message()
check("a chat compacted after the target is refused", rc.get("ok") is False
      and "compact" in rc.get("note", "").lower(), str(rc))
chat_with([{"role": "assistant", "content": "no user turn at all"}])
rn = w.edit_last_message()
check("nothing to edit says so", rn.get("ok") is False and "nothing" in rn.get("note", ""),
      str(rn))

print("\n=== 7. _apply_pending_edit: the rewind itself ===")
chat_with(list(msgs), title="Old Title")
keep = w._apply_pending_edit(w.current_chat(), 0)
check("the rewind runs", keep is True)
check("everything from the target on is gone",
      w.current_chat()["messages"] == [], str(w.current_chat()["messages"]))
# This proves only the RESET. The recompute happens later in send_message(), which this direct call
# never reaches - section 11b covers the end-to-end behaviour.
check("rewriting the FIRST turn resets the title so auto-title can recompute it",
      w.current_chat()["title"] == "New Chat", w.current_chat()["title"])

chat_with([{"role": "user", "content": "first"}, {"role": "assistant", "content": "a"},
           {"role": "user", "content": "second"}, {"role": "assistant", "content": "b"}],
          title="Kept")
w._apply_pending_edit(w.current_chat(), 2)
check("a later-turn rewind keeps the earlier history",
      [mm["content"] for mm in w.current_chat()["messages"]] == ["first", "a"])
check("and does NOT rename the session", w.current_chat()["title"] == "Kept")

print("\n=== 8. the manifests survive: the discarded turn's files stay undoable ===")
victim = tmp / "written_by_the_discarded_turn.py"
victim.write_text("print('already on disk')\n", encoding="utf-8")
chat_with(list(msgs), checkpoints=[{"turn_id": "t1", "created": "now",
                                    "files": [str(victim)]}])
w._apply_pending_edit(w.current_chat(), 0)
check("the rewind did NOT touch the file", victim.is_file())
check("the checkpoint manifest is KEPT so Revert still works",
      len(w.current_chat()["checkpoints"]) == 1, str(w.current_chat()["checkpoints"]))

print("\n=== 9. the target moving: refuse rather than rewind the wrong message ===")
chat_with([{"role": "user", "content": "original"}, {"role": "assistant", "content": "reply"}])
before = json.dumps(w.current_chat()["messages"])
# A steering message arrives after the editor was opened: "last" now means something else.
w.current_chat()["messages"].append({"role": "user", "content": "actually, stop that"})
moved = w._apply_pending_edit(w.current_chat(), 0)
check("a moved target aborts the send", moved is False)
check("and nothing was truncated", json.dumps(w.current_chat()["messages"]) != before
      and len(w.current_chat()["messages"]) == 3, str(w.current_chat()["messages"]))
check("None means no pending edit and is a no-op",
      w._apply_pending_edit(w.current_chat(), None) is True)

print("\n=== 10. the finally: a bailed-out send must not leave the flag armed ===")
# send_message() returns early on empty input, long before the rewind hook. If _replace_index
# survived that, the NEXT ordinary send would silently rewind the chat.
chat_with([{"role": "user", "content": "keep me"}, {"role": "assistant", "content": "and me"}])
api.send("", replace_index=0)          # empty text -> send_message bails early
check("the staged rewind is cleared even when the send bails out",
      w._replace_index is None, repr(w._replace_index))
check("and the chat is untouched", len(w.current_chat()["messages"]) == 2)
api.send("ordinary message")
# Asserted by CONTENT, not by count. There is no inference server here, so no assistant reply is
# appended - a count of 4 was my own wrong assumption about what a send produces, and a count in
# general would not catch a rewind that happened to remove and re-add the same number of rows.
check("the next ordinary send did not rewind anything",
      [m.get("content") for m in w.current_chat()["messages"]]
      == ["keep me", "and me", "ordinary message"],
      str([m.get("content") for m in w.current_chat()["messages"]])[:200])
check("the flag is clear after a normal send too", w._replace_index is None)

print("\n=== 11. a real resend through the bridge ===")
cid = chat_with([{"role": "user", "content": "the first ask"},
                 {"role": "assistant", "content": "a long wrong answer"},
                 {"role": "tool", "content": "junk"}])
# PAINT FIRST. chat_with() only mutates the store, so without this the pane never contained
# "the first ask" and the repaint check below would pass whether or not the rewind repainted -
# a vacuous check that would also make the negative control for it look broken.
w.load_chat(cid, force=True)
check("setup: the original turn is on screen before the resend",
      "the first ask" in w.chat_text.content(), w.chat_text.content()[:200])
w.input_text.delete("1.0", "end")
res = api.send("the corrected ask", replace_index=0)
after = w.current_chat()["messages"]
users = [mm for mm in after if mm.get("role") == "user"]
check("the old turn is gone", not any(mm.get("content") == "the first ask" for mm in after),
      str([mm.get("content") for mm in after])[:200])
check("exactly one user message remains, the edited one",
      len(users) == 1 and users[0]["content"] == "the corrected ask",
      str([mm.get("content") for mm in users])[:200])
check("the discarded assistant turn is gone too",
      not any(mm.get("role") == "assistant" for mm in after))
check("the flag is cleared after the resend", w._replace_index is None)
pane = w.chat_text.content()
check("the discarded reply is no longer on screen (the rewind repainted)",
      "the first ask" not in pane and "a long wrong answer" not in pane, pane[:260])
check("and the resent message IS on screen", "the corrected ask" in pane, pane[:260])

print("\n=== 11b. the title recompute the C10 comment promises ===")
# _apply_pending_edit sets chat["title"] = "New Chat" on the theory that send_message()'s auto-title
# rule (deskpilot.py:14707) re-derives it from the new first message. Section 7 called
# _apply_pending_edit DIRECTLY, so it only ever proved the reset half - the recompute lives further
# down send_message() and was never exercised. A comment describing behaviour nothing tests is how
# the next refactor "simplifies" it away.
check("after resending the FIRST turn the title comes from the NEW text",
      w.chats["chats"][cid]["title"] == "the corrected ask",
      repr(w.chats["chats"][cid]["title"]))
check("and is not left as the placeholder", w.chats["chats"][cid]["title"] != "New Chat")
cid2 = chat_with([{"role": "user", "content": "first"}, {"role": "assistant", "content": "a"},
                  {"role": "user", "content": "second"},
                  {"role": "assistant", "content": "b"}], title="My Important Chat")
w.input_text.delete("1.0", "end")
api.send("second, reworded", replace_index=2)
check("editing a LATER turn preserves a hand-chosen title",
      w.chats["chats"][cid2]["title"] == "My Important Chat",
      repr(w.chats["chats"][cid2]["title"]))

print("\n=== 12. the frozen stamp still applies to a resent message ===")
# The rewind must not bypass v1.2.19's per-message stamp, or a resent turn loses its timestamp and
# the KV-cache prefix behaviour that goes with it.
u0 = [mm for mm in after if mm.get("role") == "user"][0]
check("the resent message carries its own stamp", bool(u0.get("tnote")), str(u0)[:160])
check("and the app-local keys are present for stripping", "ts" in u0 and "tnote" in u0)

print("\n=== the browser half lives in this file below the chromium guard ===")
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA
import _browser as B                                       # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium found - the shell wiring is UNVERIFIED. Install the Playwright")
    print("*** MCP browser and re-run. ***")
    print("EDIT + RESEND OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1)


def doc(chrome=None):
    c = {"chats": [{"id": "a1", "title": "T", "msgs": 2, "project": "", "running": False,
                    "selected": True}],
         "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
         "version": "test", "ctx_pct": 0, "ctx_used": 0, "ctx_window": 1000, "ctx_text": "",
         "msgs": 2, "status": "", "speed": "", "tps": "", "ttft": "", "thinking": "Default",
         "temperature": "0.7", "studio": "off", "prompt_on": True, "tools": [],
         "tools_off": False, "attachments": [], "mcp": [], "search_hits": [],
         "search_note": "", "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
         "sidebar_collapsed": False, "panel_open": False}
    c.update(chrome or {})
    return B.shell_doc(chrome=c)


print("\n=== browser: the edit button, the banner, and what Send passes ===")
r = B.run_html(doc(), r"""
  const out = {};
  const $ = (i) => document.getElementById(i);
  /* Both dialogs are NATIVE. Under --dump-dom nothing can dismiss them, so Chromium blocks
     forever and the harness times out - which looks exactly like an app bug. Stubbed, and BOTH
     branches asserted below, so the gates are tested rather than stepped over. */
  window.__promptAnswer = "the first ask";
  window.prompt = (title, value) => { window.__promptSeen = {title, value};
                                      return window.__promptAnswer; };
  window.__confirmAnswer = true;
  window.confirm = (msg) => { window.__confirmSeen = msg;
                              return window.__confirmAnswer; };
  const answers = (n, extra) => {
    window.__dpResponses = window.__dpResponses || {};
    window.__dpResponses.edit_last_message = Object.assign(
      {ok: true, index: 0, text: "the first ask", attachments: ["shot.png"],
       discarded: {messages: n, tool_calls: 2, checkpoints: 1}}, extra || {});
  };
  /* The wrapper is a PLAIN IIFE, not async (test_panel_render.py documents this), so waiting is
     done by RETURNING a promise - `await` here is a SyntaxError that would fail the whole half.
     editLast() resolves through call()'s promise, so each action and its assertions run as
     separate steps with a tick between them; asserting in the same tick would read the
     pre-settlement state and pass vacuously. */
  const steps = [];
  const step = (fn) => steps.push(fn);

  out.buttonExists = !!$("edit");
  out.barHiddenAtBoot = $("editbar").classList.contains("hidden");

  step(() => { answers(3); window.__promptAnswer = null; $("edit").click(); });
  step(() => {                                  // cancel at the prompt costs nothing
    out.cancelStagesNothing = pendingEdit === null;
    out.cancelKeepsComposer = $("text").value === "";
  });
  step(() => {
    window.__promptAnswer = "edited text"; window.__confirmAnswer = false;
    window.__confirmSeen = "";
    $("edit").click();
  });
  step(() => {                                  // refusing the discard costs nothing
    out.refusedConfirmStagesNothing = pendingEdit === null;
    out.confirmWasAsked = /Discard 2 later messages/.test(window.__confirmSeen || "");
    out.confirmNamesTheRisk = /STAY written/.test(window.__confirmSeen || "")
                           && /Revert/.test(window.__confirmSeen || "");
    out.promptWasPrefilled = (window.__promptSeen || {}).value === "the first ask";
  });
  step(() => { window.__confirmAnswer = true; $("edit").click(); });
  step(() => {
    out.staged = !!pendingEdit && pendingEdit.index === 0;
    out.composerFilled = $("text").value === "edited text";
    out.barVisible = !$("editbar").classList.contains("hidden");
    out.barSaysFilesStay = /NOT undone/.test($("editbar").textContent);
    out.barCountsToolCalls = /2 tool calls/.test($("editbar").textContent);
  });
  step(() => { window.__calls = []; doSend(); });
  step(() => {
    /* The stub records [name, ARGS_ARRAY], so the arguments live at c[1][i] - not c[2]/c[3].
       Reading sent[0][2] is undefined, and `undefined === 0` is False, so these two failed loudly
       rather than passing vacuously; the fix is the index, not the expectation. */
    const sent = (window.__calls || []).filter(c => c[0] === "send");
    out.sendCarriesIndex = sent.length === 1 && sent[0][1][1] === 0;
    out.sendCarriesAttachments = sent.length === 1
        && JSON.stringify(sent[0][1][2]) === JSON.stringify(["shot.png"]);
    out.bannerClearedAfterSend = pendingEdit === null
        && $("editbar").classList.contains("hidden");
    out.composerEmptied = $("text").value === "";
  });
  step(() => { $("text").value = "next message"; window.__calls = []; doSend(); });
  step(() => {
    const s2 = (window.__calls || []).filter(c => c[0] === "send");
    /* s2[0].length is ALWAYS 2 ([name, args]) - asserting that would have been vacuous. The thing
       that matters is the argument count: a plain send passes one, a resend passes three. */
    out.nextSendIsPlain = s2.length === 1 && s2[0][1].length === 1;   // no stray index
    $("text").value = "";
  });
  step(() => { answers(1); window.__confirmSeen = ""; $("edit").click(); });
  step(() => {
    out.noConfirmWhenNothingAfter = window.__confirmSeen === "" && !!pendingEdit;
    const x = $("editbar").querySelector(".x");
    if (x) x.click();
  });
  step(() => {
    out.xDropsResend = pendingEdit === null;
    out.xKeepsTypedText = $("text").value === "edited text";   // becomes a NEW message
    $("text").value = "";
  });
  step(() => {
    answers(0, {ok: false, text: "", index: null, note: "the turn is still running"});
    window.__toasts = [];
    window.toast = (t) => { window.__toasts.push(t); };   // a function decl IS on window
    $("edit").click();
  });
  step(() => {
    out.refusalToldTheUser = window.__toasts.some(t => /still running/.test(t));
    out.refusalStagedNothing = pendingEdit === null;
  });
  step(() => { answers(3); window.__confirmAnswer = true; $("edit").click(); });
  step(() => {
    out.stagedAgain = !!pendingEdit;
    /* renderChrome() takes NO arguments - it reads the global S. Passing a state object would
       have been silently ignored and the check below would pass for the wrong reason. */
    S.current = "a2";
    renderChrome();
  });
  step(() => { out.switchChatCleared = pendingEdit === null; });

  return steps.reduce((p, fn) => p.then(() => new Promise(
      res => setTimeout(() => { fn(); res(); }, 40))), Promise.resolve()).then(() => out);
""")

print()
for k, want, why in [
    ("buttonExists", True, "the composer needs an entry point"),
    ("barHiddenAtBoot", True, "the banner must not be visible with no pending resend"),
    ("cancelStagesNothing", True, "Escape/cancel at the prompt must cost nothing"),
    ("cancelKeepsComposer", True, "cancelling must not scribble in the composer"),
    ("refusedConfirmStagesNothing", True, "refusing the discard must cost nothing"),
    ("confirmWasAsked", True, "discarding later messages needs an explicit yes"),
    ("confirmNamesTheRisk", True, "it must say files stay written and point at Revert"),
    ("promptWasPrefilled", True, "the editor starts from the message being edited"),
    ("staged", True, "accepting stages the index"),
    ("composerFilled", True, "the edited text lands in the composer"),
    ("barVisible", True, "the user can see this send is a resend"),
    ("barSaysFilesStay", True, "the banner repeats the disk caveat"),
    ("barCountsToolCalls", True, "the banner names what is being discarded"),
    ("sendCarriesIndex", True, "Send passes the staged index"),
    ("sendCarriesAttachments", True, "Send carries the old attachments"),
    ("bannerClearedAfterSend", True, "a resend must not arm the next send too"),
    ("composerEmptied", True, "normal send behaviour preserved"),
    ("nextSendIsPlain", True, "the send AFTER a resend must not rewind anything"),
    ("noConfirmWhenNothingAfter", True, "resending the only turn discards nothing"),
    ("xDropsResend", True, "the x turns it back into a new message"),
    ("xKeepsTypedText", True, "dropping the resend must not lose the typing"),
    ("refusalToldTheUser", True, "an unavailable edit explains itself"),
    ("refusalStagedNothing", True, "and stages nothing"),
    ("stagedAgain", True, "setup for the chat-switch check"),
    ("switchChatCleared", True, "the index belongs to the chat it was staged in"),
]:
    check(k, r.get(k) == want, "got %r  (%s)" % (r.get(k), why))
errs = r.get("__dpErrors") or []
check("no page errors", not errs, errs[:4])

print("\nEDIT + RESEND OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
