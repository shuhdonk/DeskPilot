# -*- coding: utf-8 -*-
r"""C12: per-chat sidebar state (running / pending / finished) in the web shell.

WHY THIS SUITE EXISTS. Two separate defects live here, and neither could be seen by a source grep.

1. A PRE-EXISTING bug found while implementing this: `_chrome_state` set `"running": cid == running`
   where `running = self._run_chat_id`, and `_run_chat_id` is assigned at two sites and NEVER reset.
   So the green "Generating" pulse stayed lit on the last-run chat for the rest of the session, on a
   turn that had already finished. Measured headlessly before touching anything: `_busy` False,
   `running` still True. A sidebar that lies about activity is worse than no sidebar.

2. The C12 feature itself. Quecto's Sidebar.svelte has FIVE states, not the two this SOW recorded:
   needs-you (amber, "Pending" - a held approval or question), background (blue), working (green
   pulse), finished (grey), idle. `Pending` means WAITING ON YOU, not "queued". DeskPilot runs at
   most one turn at a time (`_busy` is one bool, `_run_chat_id` one string), so `background` has no
   analogue here and is deliberately NOT faked; `pending` and `finished` do.

Both halves are asserted: the app's own signals, and the rendered pixels. The colour half is measured
from computed styles because the first version of this feature shipped a CSS comment claiming
"6.25:1 and 4.92:1, both over AA" that was wrong on both counts - the row's background changes with
hover/.sel/.multi, and in the light theme every hue token fails on a selected row.
"""
import json
import re
import sys
import threading
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app                                                # noqa: E402

PASS = FAIL = 0
fails = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        fails.append(name)
        print("FAIL  %s   %s" % (name, str(detail)[:400]))


# ── isolate the store BEFORE constructing anything ───────────────────────────
tmp = Path(tempfile.mkdtemp(prefix="c12_"))
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model",
             "api_key": "", "window_geometry": "1280x800+100+100"})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"

app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                                        # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
api = web_main.Api(w)

print("=== 1. the signals the app publishes ===")
for name in ("_await_user_begin", "_await_user_end", "_awaiting_user",
             "_on_chat_state_change"):
    check("DeskpilotApp defines %s" % name, hasattr(app.DeskpilotApp, name), name)
check("the base hook is a no-op, so Tk is unaffected",
      app.DeskpilotApp._on_chat_state_change(w) is None, "Tk must not gain a repaint path")
w._chrome_dirty = False
w._on_chat_state_change()
check("the web override marks chrome dirty", w._chrome_dirty is True,
      "without this, 'waiting for you' reaches the page only on the next unrelated repaint")
w._chrome_dirty = False

check("the counter starts clean", w._awaiting_user() is False, w._await_user)
w._await_user_begin()
check("one parked modal means awaiting", w._awaiting_user() is True, w._await_user)
w._await_user_begin()
w._await_user_end()
check("a nested wait does NOT clear the outer one", w._awaiting_user() is True,
      "count=%s - a bool would have been cleared by the inner exit" % w._await_user)
w._await_user_end()
check("and it clears when the last one leaves", w._awaiting_user() is False, w._await_user)
w._await_user_end()
check("an extra end cannot drive the count negative", w._await_user == 0,
      "a negative count would leave the state permanently wrong, not one short")

hits = []
def _park():
    w._await_user_begin()
    hits.append(w._awaiting_user())
    w._await_user_end()
ts = [threading.Thread(target=_park) for _ in range(8)]
[t.start() for t in ts]
[t.join() for t in ts]
check("8 threads begin/end without losing the count", w._await_user == 0 and hits,
      w._await_user)
check("every thread saw itself as awaiting while parked", all(hits), hits)

print("\n=== 2. only the HUMAN-facing waits are wrapped ===")
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
begins = re.findall(r"^\s*self\._await_user_begin\(\)", src, re.M)
ends = re.findall(r"^\s*self\._await_user_end\(\)", src, re.M)
check("exactly three begin sites (permission, ask_user_question, elicitation)",
      len(begins) == 3, len(begins))
check("every begin has a matching end", len(begins) == len(ends), (len(begins), len(ends)))
check("each is inside a try/finally, so an exception cannot strand the flag",
      len(re.findall(r"finally:\s*\n\s*self\._await_user_end\(\)", src)) == 3,
      "a leaked +1 would pin every chat's dot to 'waiting' forever")
waits = len(re.findall(r"_interruptible_wait\(", src)) - 1      # minus the def
check("NOT every interruptible wait is wrapped", waits > len(begins),
      "%d waits vs %d wrapped - the MCP response queue and the clipboard marshals wait on a "
      "server or the pump, not on a person" % (waits, len(begins)))
def method_body(name):
    """Slice a 4-indent method out of deskpilot.py: from its `def` to the next sibling `def`.

    A fixed character window is the wrong tool: the first attempt used {0,1200} and silently matched
    nothing for the clipboard methods (their bodies are longer), so the check reported 'not found'
    rather than a verdict. Slicing to the next sibling def is exact and cannot go vacuous.
    """
    m = re.search(r"^    def %s\b" % re.escape(name), src, re.M)
    if not m:
        return None
    nxt = re.search(r"^    def \b", src[m.end():], re.M)
    return src[m.start(): m.end() + (nxt.start() if nxt else 0)]


for label, meth in (("MCP response queue", "_request"),
                    ("clipboard write", "_tool_set_clipboard"),
                    ("clipboard read-back", "_tool_get_clipboard_text")):
    body = method_body(meth)
    check("%s exists and waits interruptibly" % label,
          bool(body) and "_interruptible_wait(" in body,
          "method renamed or gone - this check would be vacuous" if not body else "no wait")
    check("%s is NOT treated as awaiting a human" % label,
          bool(body) and "_await_user_begin" not in body,
          "wrapped" if body else "NOT FOUND")
for meth in ("_ask_permission_modal", "_ask_user_question_dialog", "_mcp_elicit"):
    body = method_body(meth)
    check("%s DOES wrap its wait" % meth,
          bool(body) and "_await_user_begin" in body and "_await_user_end" in body,
          "missing" if not body else body[:0])

print("\n=== 2b. the WEB overrides are the ones that actually run ===")
# web_main replaces all three dialogs with page-side versions, so wrapping the Tk copies alone would
# leave the feature dead in the only build that paints the dot. Proved BEHAVIOURALLY: a stub dialog
# records what the counter says at the instant it is shown, so an unwrapped override is caught even
# though the source still contains the word 'await'.
class _StubDialogs:
    def __init__(self, answer):
        self.answer = answer
        self.seen = []
        self.entered = 0

    def _ask(self, *a, **k):
        self.entered += 1
        self.seen.append(w._awaiting_user())      # what the sidebar would show RIGHT NOW
        return self.answer

    askpermission = askquestion = askstring = _ask


class _Win:
    pass


for meth, args, want, label in (
        ("_ask_permission_modal", ("run_shell", {"command": "dir"}), True, "permission"),
        ("_ask_user_question_dialog", ("Which?", ["a", "b"]), "a", "ask_user_question"),
        ("_elicit_dialog", ("srv", {"requestedSchema": {"properties": {"x": {"type": "string"}}}}),
         {"action": "accept", "content": {"x": "a"}}, "elicitation")):
    stub = _StubDialogs("allow" if meth == "_ask_permission_modal" else
                        ("a" if meth == "_ask_user_question_dialog" else "x=a"))
    w._dialogs, w._win = stub, _Win()
    w._await_user = 0
    try:
        got = getattr(w, meth)(*args)
    except Exception as exc:                       # noqa: BLE001
        got = "RAISED %r" % exc
    check("%s: the web override announces it is awaiting a human" % label,
          stub.seen == [True], "counter at dialog time: %s" % stub.seen)
    check("%s: and clears it afterwards" % label, w._await_user == 0, w._await_user)
    check("%s: the answer is unchanged by the wrapping" % label, got == want, (got, want))

# An exception inside the dialog must not strand the counter at +1 (that would pin every chat to
# 'waiting' for the rest of the session).
boom = _StubDialogs("x")
def _raise(*a, **k):
    boom.entered += 1
    raise RuntimeError("page went away")
boom._ask = _raise
boom.askpermission = boom.askquestion = boom.askstring = _raise
w._dialogs, w._win, w._await_user = boom, _Win(), 0
try:
    w._ask_permission_modal("run_shell", {"command": "dir"})
except RuntimeError:
    pass
else:
    check("a raising dialog still propagates", False, "it was swallowed")
check("a dialog that RAISES still clears the counter", w._await_user == 0,
      "the finally must cover the exception path, not just the happy one")
w._dialogs = None
w._win = None

print("\n=== 3. the stuck-dot fix (pre-existing bug) ===")
# _init_ui already creates one chat, so new_chat() is called twice more for three total. Counted from
# the store rather than assumed: a hardcoded "3" here went red because the boot chat was not in it.
w.new_chat(); w.new_chat()
w._refresh_chat_list()
ids = list(w.chats["order"])
check("at least three chats to work with", len(ids) >= 3, ids)
a, b, c = ids[0], ids[1], ids[2]

def rows():
    return {x["id"]: x for x in w._chrome_state()["chats"]}

w._busy, w._run_chat_id = True, a
r = rows()
check("mid-turn: the running chat is marked running", r[a]["running"] is True, r[a])
check("and no other chat is", not any(x["running"] for i, x in r.items() if i != a),
      {i: x["running"] for i, x in r.items()})

w._busy = False                      # exactly what a finished turn leaves behind
r = rows()
check("after the turn: the dot goes OUT", r[a]["running"] is False,
      "_run_chat_id is never reset, so comparing the id alone kept the pulse lit forever "
      "(run=%r busy=%r)" % (w._run_chat_id, w._busy))
check("_run_chat_id itself is left alone (other code reads it)", w._run_chat_id == a,
      "the fix belongs in the projection, not in a flag other paths own")

w._busy, w._run_chat_id, w._await_user = True, a, 1
r = rows()
check("a parked turn is BOTH running and pending", r[a]["running"] and r[a]["pending"], r[a])
check("pending is scoped to the running chat, not app-global",
      not any(x["pending"] for i, x in r.items() if i != a),
      {i: x["pending"] for i, x in r.items()})
w._await_user = 0

print("\n=== 4. 'finished' = a turn that ended while you were elsewhere ===")
w._busy, w._run_chat_id, w._await_user = True, a, 0
w.current_chat_id = b                       # the user is looking at B
w._finish_turn_ui()
r = rows()
check("the turn that ended off-screen is marked finished", r[a]["finished"] is True, r[a])
check("the chat being viewed is NOT marked", r[b]["finished"] is False, r[b])
check("and the dot is off now that the turn is over", r[a]["running"] is False, r[a])

w.load_chat(a)
r = rows()
check("opening the chat acknowledges it", r[a]["finished"] is False,
      "the marker must clear on view or it becomes a permanent badge")
check("the marker field is cleared too", w._turn_done_unseen is None, w._turn_done_unseen)

w._busy, w._run_chat_id = True, a
w.current_chat_id = a                       # the user IS watching
w._finish_turn_ui()
check("a turn that ends on the chat you are reading is NOT marked",
      w._turn_done_unseen is None, w._turn_done_unseen)

w._busy, w._run_chat_id = True, a
w.current_chat_id = b
w._finish_turn_ui()
w.load_chat(c)
r = rows()
check("viewing a THIRD chat does not wipe A's marker", r[a]["finished"] is True,
      "guarded on equality so B or C cannot clear A")

check("the three flags are JSON-serialisable for the bridge",
      json.dumps(rows()) is not None, "the bridge only carries JSON")
check("every chat row carries all three flags",
      all({"running", "pending", "finished"} <= set(x) for x in rows().values()),
      list(rows().values())[:1])

print("\n=== 5. the bridge exposes it ===")
boot = api.boot()
check("boot() carries the chat rows", isinstance(boot.get("chrome"), dict)
      and boot["chrome"].get("chats"), list(boot)[:8] if isinstance(boot, dict) else boot)
check("and those rows carry the flags",
      all({"running", "pending", "finished"} <= set(x)
          for x in (boot["chrome"].get("chats") or [{}])),
      (boot["chrome"].get("chats") or [{}])[:1])

# ── the half a source grep cannot see: what the page PAINTS ─────────────────
print("\n=== 6. rendered markers (headless Chromium) ===")
import _browser as B                                                   # noqa: E402

def painted(pending_chat, running_chat, finished_chat):
    """Drive the REAL app into a state, then read what the page paints for it."""
    w._busy = bool(running_chat or pending_chat)
    w._run_chat_id = pending_chat or running_chat
    w._await_user = 1 if pending_chat else 0
    w._turn_done_unseen = finished_chat
    return B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>"), r"""
      const out = [];
      for (const row of document.querySelectorAll('.chatrow')) {
        const pend = row.querySelector('.cstate.pend');
        const done = row.querySelector('.cstate.done');
        const dot  = row.querySelector('.crun');
        const marks = row.querySelectorAll('.cstate, .crun');
        const el = pend || done;
        const cs = el ? getComputedStyle(el) : null;
        /* getBoundingClientRect, NOT computed style: an element whose parent has
           `display:contents` paints no box yet still reports the specified background. */
        const box = el ? el.getBoundingClientRect() : null;
        out.push({
          idx: out.length,
          title: (row.querySelector('.ctitle') || {}).textContent,
          nMarks: marks.length,
          kind: pend ? 'pend' : (done ? 'done' : (dot ? 'dot' : 'none')),
          text: el ? el.textContent.trim() : null,
          bg: cs ? cs.backgroundColor : null,
          fg: cs ? cs.color : null,
          w: box ? Math.round(box.width) : 0,
          h: box ? Math.round(box.height) : 0,
        });
      }
      return {rows: out, n: out.length};
    """)

def contrast(fg, bg):
    def lin(u):
        u = u / 255.0
        return u / 12.92 if u <= 0.03928 else ((u + 0.055) / 1.055) ** 2.4
    def L(c):
        m = re.findall(r"[\d.]+", str(c))[:3]
        if len(m) < 3:
            return None
        r, g, b = (lin(float(x)) for x in m)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    la, lb = L(fg), L(bg)
    if la is None or lb is None:
        return None
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)

res = painted(a, None, b)
# Indexed by ROW POSITION, not by kind: every chat is titled "New Chat" in a fresh store, so a
# title lookup could silently match the wrong row, and a dict keyed by kind would collapse two rows
# that happen to share a state. The page renders in store order, so idx lines up with ids[].
rows_p = {r_["idx"]: r_ for r_ in (res.get("rows") or [])}
pend, done = rows_p.get(0) or {}, rows_p.get(1) or {}
check("row order matches the store order (the test's premise)",
      [i for i in sorted(rows_p)] == list(range(len(ids))), sorted(rows_p))
check("the parked chat's row is the one marked pending", pend.get("kind") == "pend", res.get("rows"))
check("pending reads as a WORD, not a dot - a glance must not be enough",
      pend.get("text") == "waiting", pend.get("text"))
check("the finished chat's row is marked done", done.get("kind") == "done", res.get("rows"))
check("a chat with no state shows nothing",
      all(rows_p[i].get("kind") == "none" for i in range(2, len(ids))),
      [rows_p.get(i) for i in range(2, len(ids))])
check("AT MOST ONE marker per row",
      all(r_["nMarks"] <= 1 for r_ in (res.get("rows") or [])),
      [(r_["idx"], r_["nMarks"]) for r_ in (res.get("rows") or [])])
check("every row was painted, so the loop is not measuring an empty list",
      res.get("n") == len(ids), "page=%s rows, store=%s chats" % (res.get("n"), len(ids)))

pend = rows_p.get(0) or {}
done = rows_p.get(1) or {}
for label, row in (("pending", pend), ("finished", done)):
    check("%s chip is actually PAINTED (has a box and a solid background)" % label,
          (row.get("w") or 0) > 20 and (row.get("h") or 0) > 0
          and (row.get("bg") or "rgba(0, 0, 0, 0)") != "rgba(0, 0, 0, 0)",
          row)
    ratio = contrast(row.get("fg"), row.get("bg"))
    check("%s text clears WCAG AA on its own chip" % label,
          ratio is not None and ratio >= 4.5,
          "%.2f:1  %s on %s" % (ratio or 0, row.get("fg"), row.get("bg")))

# Hue family is a standing owner rule: pending stays amber, done stays blue. Compared against the
# tokens' own painted values rather than a remembered hex, so a palette retune cannot fail this.
ref = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>"), r"""
  const mk = (v) => { const d = document.createElement('div');
    d.style.color = 'var(' + v + ')'; document.body.appendChild(d);
    const c = getComputedStyle(d).color; d.remove(); return c; };
  const pend = document.querySelector('.cstate.pend');
  const done = document.querySelector('.cstate.done');
  return {warn: mk('--warning'), accent: mk('--accent'),
          pendBg: pend ? getComputedStyle(pend).backgroundColor : null,
          doneBg: done ? getComputedStyle(done).backgroundColor : null};
""")
check("pending keeps the AMBER hue family", ref.get("pendBg") == ref.get("warn"),
      "%s vs %s" % (ref.get("pendBg"), ref.get("warn")))
check("finished keeps the BLUE hue family", ref.get("doneBg") == ref.get("accent"),
      "%s vs %s" % (ref.get("doneBg"), ref.get("accent")))

# The light theme is where the first attempt failed: every hue token dropped under AA on a selected
# row. An opaque chip must be immune, so assert it there too.
lres = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>"), r"""
  document.documentElement.setAttribute('data-theme', 'light');
  const out = [];
  for (const el of document.querySelectorAll('.cstate')) {
    const cs = getComputedStyle(el), b = el.getBoundingClientRect();
    out.push({cls: el.className, bg: cs.backgroundColor, fg: cs.color,
              w: Math.round(b.width), h: Math.round(b.height)});
  }
  return {chips: out};
""")
for chip in (lres.get("chips") or []):
    ratio = contrast(chip.get("fg"), chip.get("bg"))
    check("light theme: %s still clears AA" % chip.get("cls"),
          ratio is not None and ratio >= 4.5,
          "%.2f:1  %s on %s" % (ratio or 0, chip.get("fg"), chip.get("bg")))
check("light theme actually produced chips to measure",
      len(lres.get("chips") or []) > 0, lres)

# Priority, asserted on pixels rather than in a comment. Row 0 is chat `a`, the parked one.
w._busy, w._run_chat_id, w._await_user, w._turn_done_unseen = True, a, 1, None
pres = B.run_html(B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>"), r"""
  const row = document.querySelectorAll('.chatrow')[0];
  return row ? {n: row.querySelectorAll('.cstate, .crun').length,
                pend: !!row.querySelector('.cstate.pend'),
                dot: !!row.querySelector('.crun')} : null;
""")
check("a chat that is BOTH running and parked shows only 'waiting'",
      pres and pres.get("n") == 1 and pres.get("pend") is True and pres.get("dot") is False, pres)

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
