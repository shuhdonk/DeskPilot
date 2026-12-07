# -*- coding: utf-8 -*-
r"""v1.2.87: the welcome greeting must render on the LEFT, and real user turns on the right.

Owner, 2026-11-13, screenshot of a fresh chat: "shouldn't this message be on the left side?"
The greeting "Hi! I'm **Deskpilot**, your local AI assistant..." was in a user bubble.

Cause: `_USER_TAGS = {"user_hdr", "body"}`, and `body` is NOT exclusive to user turns -
`_render_welcome` writes its greeting with `["body"]`, the same tag `render_user_message` uses for
your text. A per-line tag test therefore cannot tell them apart, and the greeting became a user
turn. The header line above is the real marker: every assistant reply begins with `asst_hdr`
(`render_markdown_full` and `_begin_assistant_block` both write it), user turns with `user_hdr`.

So an ambiguous `body` line now inherits the nearest header's role. Two things this suite exists to
protect, because both are easy to break from here:
  * the FIX: welcome text is `turn asst` (left, unboxed)
  * the REGRESSION RISK: a real user turn must STILL be `turn user`. This is shared logic on the
    path every message takes, so a fix that only checks the welcome half would go green while
    silently moving the user's own messages to the left.
Also pinned: `dim` deliberately keeps its own role (the timestamp line renders left of the bubble -
inheriting would drag it right and change a layout the owner already approved).
"""
import io
import os
import pathlib
import datetime
import re
import shutil
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

fail = []
ok = 0


def check(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail.append(name)
        print("FAIL %s%s" % (name, ("  <- " + str(extra)[:220]) if extra else ""))


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")
TH = (HERE / "transcript_html.py").read_text(encoding="utf-8", errors="replace")

print("=== 1. source: the shared-tag trap is documented, not silently patched ===")
check("_USER_TAGS still contains body (the tag is genuinely shared, not removed)",
      re.search(r'_USER_TAGS\s*=\s*frozenset\(\{"user_hdr",\s*"body"\}\)', TH) is not None)
check("and the role logic disambiguates body by the nearest header",
      re.search(r'elif "body" in tags:\s*\n\s*role = last_hdr', TH) is not None)
check("last_hdr is initialised BEFORE the loop (an unbound local would crash every render)",
      re.search(r'last_hdr = "user"\s*\n\s*i = 0', TH) is not None)

print("\n=== 2. source: the top-bar project label is KEPT and green ===")
# It is the active project - the thing that decides which project's MEMORY.md gets injected -
# so it is information, not chrome. Owner first asked for it removed, then (learning what it
# was) to keep it in green instead of gray. Both halves are pinned so neither can silently
# flip back.
check("the #t-proj element is in the markup", 'id="t-proj"' in UI)
check("renderChrome writes it from S.project",
      re.search(r'\$\("t-proj"\)\.textContent\s*=\s*S\.project', UI) is not None)
check(".proj is coloured with the green token, not --dim",
      re.search(r"\.proj\{color:var\(--success\)", UI) is not None)
# Owner 2026-11-13, seeing .87 on screen: "you did not add the work [word] Project: in front of
# the active project though" + make both bold. The bare middle-dot separator was the whole reason
# the label read as decoration and nearly got deleted, so the WORD is the point - pin it, not just
# the colour. 650 is this file's own bold convention (.brand-name, .panel-title), not a new value.
check("it is labelled 'Project: ' rather than a bare separator",
      re.search(r'S\.project \? "Project: " \+ S\.project : ""', UI) is not None)
check("and no middle-dot separator is left on that line",
      '"\u00b7 " + S.project' not in UI and '"\xb7 " + S.project' not in UI)
check("and .proj is bold at the file's 650 weight",
      re.search(r"\.proj\{[^}]*font-weight:650", UI) is not None)
check("--success is defined in BOTH themes (light mode must not fall back)",
      len(re.findall(r"--success\s*:\s*#", UI)) >= 2)
check("the sidebar still shows the project per chat", "c.project" in UI)

tmp = pathlib.Path(tempfile.mkdtemp(prefix="welrole_"))
os.environ["DESKPILOT_DATA_DIR"] = str(tmp)
import deskpilot as app
from transcript_buffer import TranscriptBuffer
from transcript_html import HtmlRenderer

app.SETTINGS_FILE = tmp / "s.json"
app.CHATS_FILE = tmp / "c.json"


def fresh():
    a = app.DeskpilotApp.__new__(app.DeskpilotApp)
    a.settings = dict(app.DEFAULT_SETTINGS)
    a.chat_text = TranscriptBuffer(app=a)
    a._configure_text_tags()
    a._viewing_run_chat = lambda: False
    a._studio_active = lambda: False
    a._closed = False
    a._autoscroll = lambda: None
    a._post = lambda fn=None, *x: fn(*x) if fn else None
    return a


def roles(a):
    """[(role, first 60 chars of the WHOLE turn)] for each block the renderer emits.

    ⚠ Split on the turn-open markers rather than matching `<div class="turn X">(.*?)</div>`:
    a turn CONTAINS nested divs (the header, each paragraph), so a non-greedy match stops at the
    first inner `</div>` and reports only the header text - "You", "Deskpilot" - which made the
    first draft of this suite fail on correct code. Turns are siblings at top level, so the text
    between two open-markers IS one turn.
    """
    html = HtmlRenderer(a.chat_text.tag_map()).render(a.chat_text)
    parts = re.split(r'<div class="turn (user|asst)">', html)
    out = []
    for i in range(1, len(parts) - 1, 2):
        txt = re.sub(r"<[^>]+>", " ", parts[i + 1])
        out.append((parts[i], re.sub(r"\s+", " ", txt).strip()[:60]))
    return out


print("\n=== 3. the welcome greeting renders LEFT, unboxed ===")
a = fresh()
a._render_welcome()
r = roles(a)
check("welcome produced blocks", bool(r), r)
check("the greeting is NOT in a user bubble (the reported bug)",
      not any(role == "user" and "local AI assistant" in t for role, t in r), r)
check("it is in the assistant group instead",
      any(role == "asst" and "local AI assistant" in t for role, t in r), r)
check("and the Deskpilot header itself stayed assistant-side",
      r and r[0][0] == "asst", r[:2])

print("\n=== 4. REGRESSION: a real user turn still renders RIGHT ===")
b = fresh()
b.render_user_message("please fix the bubble")
r2 = roles(b)
check("the user's text is still a user bubble",
      any(role == "user" and "fix the bubble" in t for role, t in r2), r2)
check("and it did not get swept to the left by the new inheritance",
      not any(role == "asst" and "fix the bubble" in t for role, t in r2), r2)

print("\n=== 5. REGRESSION: assistant prose still renders LEFT ===")
c = fresh()
c.render_markdown_full("Some **assistant** prose.\n\nSecond paragraph.", None, {})
r3 = roles(c)
check("assistant prose is assistant-side",
      any(role == "asst" and "assistant" in t for role, t in r3), r3)
check("and none of it became a user bubble",
      not any(role == "user" for role, _ in r3), r3)

print("\n=== 6. a real conversation keeps the two sides separate ===")
d = fresh()
d._render_welcome()
d.render_user_message("first question")
d.render_markdown_full("first answer", None, {})
d.render_user_message("second question")
r4 = roles(d)
seq = [role for role, _ in r4]
check("welcome -> user -> asst -> user, in that order",
      seq[:4] == ["asst", "user", "asst", "user"], seq)
check("the two user turns did not merge with the welcome (that was the old failure shape)",
      sum(1 for role, _ in r4 if role == "user") == 2, seq)

print("\n=== 7. the user timestamp stays user-side, and inheritance is body-only ===")
# ⚠ ts is an ISO STRING, exactly as the app stores it ("ts": _ts on the user append). Measured:
# fmt_msg_time returns '' for an epoch float/int and parses '2026-11-13 03:32:48' and isoformat
# fine. Two earlier drafts of this check failed on CORRECT code by passing a pre-formatted
# display string, then an epoch float - both produced no timestamp at all.
_TS_RAW = datetime.datetime.now().isoformat(sep=" ", timespec="seconds")
TS = app.fmt_msg_time(_TS_RAW)
check("fmt_msg_time renders the ISO ts the app actually stores", bool(TS), repr(_TS_RAW))
e = fresh()
e.render_user_message("hello", ts=_TS_RAW)
r_e = roles(e)
check("the timestamp rides in the USER turn (it shares the header line)",
      any(role == "user" and TS in t for role, t in r_e), r_e)
check("and the user text is still bubbled alongside it",
      any(role == "user" and "hello" in t for role, t in r_e), r_e)
# The exclusion is deliberate and must stay deliberate: `dim` is used by assistant-side notes and
# footers, so inheriting it would move them right. Only `body` is ambiguous.
check("inheritance is keyed on body ONLY (dim deliberately excluded)",
      re.search(r'elif "body" in tags:', TH) is not None
      and 'elif "dim" in tags' not in TH, "a dim branch would move assistant footers right")

print("\n=== 8. the greeting is display-only - it must NEVER reach the model ===")
# Owner's condition for keeping the fix: "only keep welcome message if it is not included in
# the context/sent to the model." _render_welcome writes only to chat_text (the VIEW buffer);
# chat["messages"] is what builds the request. Pinned at source level: if a future edit ever
# appends the greeting to messages, this goes red.
DS = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
i = DS.find("def _render_welcome")
check("_render_welcome exists", i > 0)
wbody = DS[i:DS.find("\n    def ", i + 10)] if i > 0 else ""
check("it writes only to the view buffer (no messages append anywhere in it)",
      "chat_text" in wbody and "messages" not in wbody, wbody[:220])
check("the greeting text exists nowhere else in the app",
      DS.count("local AI assistant") == 1, DS.count("local AI assistant"))

print("\n=== 9. browser: the label PAINTS as 'Project: <name>', bold and green ===")
# Source greps prove the string is in the file; only computed style proves it reaches the screen.
# Colour is compared against the --success hexes PARSED from the CSS (either theme is accepted)
# rather than a hardcoded rgb, so an undefined token fails loudly instead of silently inheriting.
import _browser as B

if not B.browser_available():
    print("  SKIP - no Chromium on this box")
else:
    hexes = re.findall(r"--success\s*:\s*#([0-9A-Fa-f]{6})", UI)
    want = {"rgb(%d, %d, %d)" % tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
            for h in hexes}
    check("--success hexes parsed for the comparison", bool(want), hexes)
    rp = B.run_html(B.shell_doc(chrome={"project": "deskpilot", "model": "m",
                                       "version": "9.9.9", "title": "Some Chat"}), """
      const el = document.getElementById('t-proj');
      const cs = getComputedStyle(el);
      return {text: el.textContent || '', fw: cs.fontWeight, color: cs.color,
              disp: cs.display, w: Math.round(el.getBoundingClientRect().width)};
    """)
    check("painted text is 'Project: deskpilot'",
          (rp.get("text") or "") == "Project: deskpilot", repr(rp))
    check("painted font-weight is 650", str(rp.get("fw")) == "650", repr(rp.get("fw")))
    check("painted colour IS the --success token value, not an inherited fallback",
          re.sub(r"\s+", " ", rp.get("color") or "") in want,
          "got %s want one of %s" % (rp.get("color"), sorted(want)))
    check("and it is actually visible", (rp.get("disp") or "none") != "none"
          and (rp.get("w") or 0) > 40, repr(rp))

    # No project -> the label must vanish entirely, not paint "Project: " with nothing after it.
    rn = B.run_html(B.shell_doc(chrome={"model": "m", "version": "9.9.9"}), """
      const el = document.getElementById('t-proj');
      return {text: (el || {}).textContent || '', disp: el ? getComputedStyle(el).display : ''};
    """)
    check("no project -> empty text, no dangling 'Project: ' label",
          (rn.get("text") or "") == "", repr(rn))
    check("and the empty label collapses (.proj:empty)",
          (rn.get("disp") or "x") == "none", repr(rn))

shutil.rmtree(tmp, ignore_errors=True)

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "WELCOME ROLE OK", ok, len(fail)))
for n in fail:
    print("  - %s" % n)
sys.exit(1 if fail else 0)
