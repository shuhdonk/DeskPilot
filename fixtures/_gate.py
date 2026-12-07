# -*- coding: utf-8 -*-
"""One-pass verification gate for the DeskPilot web shell.

REBUILT 2026-11-09 after a buggy cleanup script deleted the original (no backup existed - it
was never authored through a tool call in this session, so nothing snapshotted it). The rebuild
is therefore held to a higher bar than the original was: `--selftest` runs every check against
a deliberately broken input and REQUIRES it to fail. A gate that cannot fail is decoration, and
"23/23 green" from a hand-written file would otherwise be unfalsifiable confidence.

Sections report independently - one failure never hides the others - because the original's most
useful property was showing the whole picture in one run.
"""
import hashlib
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
PY = sys.executable
PARENT_APP = HERE.parent / "deskpilot_data" / "deskpilot.py"      # must stay untouched
# The store the RUNNING app actually writes. It was %LOCALAPPDATA%\Deskpilot until the 2026-11-12
# cutover made the web shell primary, which runs on its own profile - so this guard was checking a
# folder that no longer exists and reporting "missing". The check itself is unchanged: it still
# sniffs for the 2026-10-30 failure (store zeroed to NUL bytes), on the store that is live now.
LIVE_STORE = pathlib.Path(os.path.expandvars(r"%LOCALAPPDATA%\DeskpilotWeb\deskpilot_chats.json"))
# Recorded by the previous gate across many sessions; a change means someone edited the app.
# Re-baselined 2026-11-11 at live v1.2.35: the owner authorised ONE change to the live
# tree - the legacy tool_permissions coercion in load_settings (a startup crash, not
# feature work; see history/legacy-tool-permissions-shape.md). This pin still trips on
# ANY further edit, so the web-first rule holds: no feature work lands in Tk during
# this programme. If it goes red and nobody authorised a live change, that is the bug.
# Re-baselined again 2026-12-03 at 37c1ed1a9aa6d9ff. The drift was FOUR hunks, all of them
# already-authorized live work, verified by diff against deskpilot.py.bak rather than assumed:
# VERSION 1.2.33->1.2.35, the tool_permissions coercion above, _spell_apply_state (shipped live
# in 1.2.34), and the Firecrawl v1->v2 endpoint change - which history/firecrawl-v2-migration.md
# records as DELIBERATELY applied to this tree, because INSTALL_LINUX.md documents the Tk entry
# point and leaving it on v1 would break Firecrawl for Linux users on 2026-12-10. The pin was
# taken before that landed, so it was stale, not violated. It still guards against any FURTHER
# edit to the live tree.
PARENT_APP_SHA = "37c1ed1a9aa6d9ff"

results = []
# Per-step wall clock. Added 2026-11-15 because the gate took 1107 s and its report said nothing
# about where the time went, so a healthy 18-minute run was indistinguishable from a hang and the
# owner had to ask. A long-running check that cannot report its own progress invites exactly that
# wasted wait; the timings also make the cost distribution visible (the controls step is about half
# the total), which is the information needed to decide whether to parallelise anything.
_t_last = [None]


def report(name, ok, detail=""):
    now = time.time()
    el = 0.0 if _t_last[0] is None else now - _t_last[0]
    _t_last[0] = now
    results.append((name, bool(ok), detail, el))
    print("%s  %s%s  [%.1fs]" % ("PASS" if ok else "FAIL", name,
                                 (" - " + detail) if detail else "", el))


# ── checks (each takes explicit inputs so --selftest can feed it bad data) ───
def check_compiles(paths):
    """Compile under warnings-as-errors: SyntaxWarning (e.g. an invalid escape in a
    docstring) is a real defect here and must not pass silently."""
    import py_compile
    import warnings
    bad = []
    scratch = tempfile.mkdtemp(prefix="gatecc_")
    for p in paths:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                # cfile must be a real writable path: os.devnull made py_compile raise on EVERY
                # file, so the check failed unconditionally - and a selftest built only from
                # negative controls reported that as 'correctly rejects bad input'.
                py_compile.compile(str(p), doraise=True,
                                   cfile=os.path.join(scratch, (pathlib.Path(p).name + ".c")))
        except Exception as e:
            bad.append("%s: %s" % (pathlib.Path(p).name, str(e)[:90]))
    return (not bad), "; ".join(bad[:3])


def check_suites(dir_path, parallel=0):
    """Run every test_*.py. rc!=0 or a Traceback fails the section.

    parallel>0 runs them in a thread pool. Measured 2026-12-03 on a 12-core box: serial is 390 s
    because each suite waits alone for a subprocess that uses one core, so the step sits on 11 idle
    cores for its whole duration. A pool of 8 finished in 148 s - but it broke three suites that
    pass solo (two Chromium fastfails, one lost timing assertion), which is why the load-sensitive
    ones below run solo afterwards on an idle machine instead of in the pool. They are not flaky
    and their assertions are not loosened; they need a quiet box.
    """
    suites = sorted(pathlib.Path(dir_path).glob("test_*.py"))
    if not suites:
        return False, "no test_*.py found (a missing suite must not read as green)"
    bad = []
    retried = []

    def one(s):
        try:
            r = subprocess.run([PY, str(s.name)], cwd=str(dir_path), capture_output=True,
                               text=True, timeout=600, encoding="utf-8", errors="replace")
            out = (r.stdout or "") + (r.stderr or "")
            if r.returncode != 0:
                tail = [l for l in out.splitlines() if "FAIL" in l or "Error" in l]
                return "%s rc=%d %s" % (s.name, r.returncode, (tail[-1:] or [""])[0][:70])
            if "Traceback" in out:
                # Show the frames. Two earlier occurrences of this failure were undiagnosable:
                # the detail said only "printed a Traceback", the output was discarded, and 40+
                # re-runs never reproduced it. A check that throws away its own evidence turns a
                # real bug into a flaky-test rumour.
                i = out.find("Traceback")
                excerpt = " ".join(out[i:i + 600].split())
                return "%s exited 0 but printed a Traceback :: %s" % (s.name, excerpt)
        except subprocess.TimeoutExpired:
            return "%s timed out" % s.name
        return None

    # A suite that fails inside the pool gets ONE re-run AFTER THE POOL DRAINS before it counts.
    # This is not a flake mask: 0xC0000409 (STATUS_STACK_BUFFER_OVERRUN - the fastfail Chromium hits
    # when the box runs out of headroom) is an environment abort, not a verdict, and a suite that
    # loses a wall-clock assertion while 5 others eat the CPU is measuring the machine. If it fails
    # on a quiet machine too, it is reported as a failure, so no code regression hides behind it.
    #
    # The retry MUST happen outside the executor. It used to run inside ex.map, so "re-run alone"
    # still had five workers live and could not tell load from a real failure - test_plan_mode_b7.py
    # failed pooled, failed that fake-quiet retry, and then passed 219/0 solo a minute later. Same
    # mistake, same shape, as the one fixed in _negative_control.one_control.
    def drain_and_retry(failed, label):
        if not failed:
            return []
        again = []
        for s in failed:
            r = one(s)
            if r is None:
                retried.append(s.name)
            else:
                again.append(r)
        if retried:
            print("   %s: %d suite(s) passed on a quiet re-run: %s"
                  % (label, len(retried), ",".join(sorted(retried))))
        return again

    # Suites known to want a quiet machine, kept out of the pool up front so they never pay for the
    # retry. An OPTIMISATION only - the retry above catches any new one by itself. See SERIAL_SUITES
    # in _negative_control.py.
    quiet = ("test_profile_edit_ui.py", "test_subagents_b8.py", "test_live_tab.py",
             "test_permissions_batch5.py", "test_plan_mode_b7.py", "test_background_b10.py",
             # agent-team Batch B: times a process-tree kill ("within seconds of stop_agent")
             "test_agents_background_b.py",
             # agent-team Batch D: times auto-wake and "no model call while it waits"
             "test_agents_employees_d.py",
             # agent-team Batch E: times hung flags against thresholds and CPU sampling
             "test_agents_hung_e.py")
    if parallel > 1:
        from concurrent.futures import ThreadPoolExecutor
        pool = [s for s in suites if s.name not in quiet]
        solo = [s for s in suites if s.name in quiet]
        with ThreadPoolExecutor(max_workers=parallel) as ex:
            pooled_bad = [(s, x) for s, x in zip(pool, ex.map(one, pool)) if x]
        bad += drain_and_retry([s for s, _ in pooled_bad], "pool")
        # v1.2.130: the SOLO lane must get the same re-run as the pool lane. It did not,
        # and that made the quiet list a trap: test_background_b10.py runs here precisely
        # BECAUSE it is load-sensitive, so when the box was still busy with the pool it
        # failed with "WinError 6: The handle is invalid", passed 133/133 alone, and was
        # still reported as a hard gate failure. Re-running is not a flake mask - a real
        # regression fails on the quiet machine too, and drain_and_retry only retries
        # something that already failed.
        solo_bad = [(s, x) for s, x in ((s, one(s)) for s in solo) if x]
        bad += drain_and_retry([s for s, _ in solo_bad], "solo")
    else:
        bad += [x for x in map(one, suites) if x]
    note = ("; NEEDED A SOLO RE-RUN (load, not code): %s" % ",".join(sorted(retried))) if retried else ""
    # 4 failures, not 3: a traceback excerpt is long, and clipping the list hid the second problem
    # behind the first one's text.
    return (not bad), ("%d suites%s; " % (len(suites), " (pool %d)" % parallel if parallel > 1 else "")) + " | ".join(bad[:4]) + note


def check_js(html_path):
    """node --check each <script> block separately: concatenating them would collide on
    duplicate `const` and report a false error."""
    t = pathlib.Path(html_path).read_text(encoding="utf-8", errors="replace")
    blocks = re.findall(r"<script[^>]*>(.*?)</script>", t, re.S)
    blocks = [b for b in blocks if b.strip()]
    bad = []
    tmpd = tempfile.mkdtemp(prefix="gatejs_")
    for i, b in enumerate(blocks):
        f = pathlib.Path(tmpd) / ("blk%d.js" % i)
        f.write_text(b, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        if r.returncode:
            bad.append("block %d: %s" % (i, (r.stderr or "").strip().splitlines()[:1]))
    return (not bad), ("%d block(s); " % len(blocks)) + "; ".join(str(x)[:90] for x in bad[:2])


def check_css_comments(html_path):
    """An unterminated /* swallows every rule after it - silently. This exact bug shipped once:
    grep said the rules were present, the CSSOM said they did not exist."""
    t = pathlib.Path(html_path).read_text(encoding="utf-8", errors="replace")
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", t, re.S))
    depth, i = 0, 0
    while i < len(css):
        if css.startswith("/*", i):
            depth += 1
            i += 2
        elif css.startswith("*/", i):
            depth -= 1
            i += 2
        else:
            i += 1
    return depth == 0, "comment nesting ends at %d" % depth


def check_bridge(html_path, main_path):
    """Every call("name", ...) the page makes must exist on Api. This is the dead-button class
    of bug: the page fires into nothing and the control looks inert with no error anywhere."""
    h = pathlib.Path(html_path).read_text(encoding="utf-8", errors="replace")
    w = pathlib.Path(main_path).read_text(encoding="utf-8", errors="replace")
    sent = set(re.findall(r'\bcall\(\s*"([a-z_][a-z0-9_]*)"', h))
    if not sent and re.search(r"\bcall\(", h):
        # Without this, a regex that matches nothing makes the whole check pass vacuously - the
        # same shape as the browser test whose selector hit no element. Detect blindness here.
        return False, "page uses call(...) but none matched the pattern - check is blind"
    m = re.search(r"^class Api\b.*?(?=^class |\Z)", w, re.S | re.M)
    if not m:
        return False, "no class Api found in web_main.py"
    have = set(re.findall(r"^    def (\w+)\(", m.group(0), re.M))
    missing = sorted(sent - have)
    return (not missing), "%d page calls; missing=%s" % (len(sent), missing or "none")


def check_no_main_thread_asserts(paths):
    """The web shell's UI thread is the pump, not threading.main_thread(); comparisons against
    it silently disable work."""
    hits = []
    for p in paths:
        t = pathlib.Path(p).read_text(encoding="utf-8", errors="replace")
        hits += ["%s:%d" % (pathlib.Path(p).name, t.count("\n", 0, m.start()) + 1)
                 for m in re.finditer(r"is\s+threading\.main_thread\(\)", t)]
    return (not hits), ", ".join(hits[:4])


def check_parent_untouched(path=PARENT_APP, sha=PARENT_APP_SHA):
    try:
        data = pathlib.Path(path).read_bytes()
    except OSError as e:
        return False, str(e)[:90]
    got = hashlib.sha256(data).hexdigest()
    return got.startswith(sha), "%s vs expected %s" % (got[:16], sha)


def check_live_store(path=LIVE_STORE):
    """The 2026-10-30 crash zeroed the store to NUL bytes; a size/shape sniff catches that class."""
    p = pathlib.Path(path)
    if not p.is_file():
        return False, "missing"
    st = p.stat()
    head = p.open("rb").read(4096)
    if st.st_size < 1_000_000:
        return False, "suspiciously small (%d B)" % st.st_size
    if head.startswith(b"\x00" * 8):
        return False, "starts with NUL run (the crash signature)"
    return True, "%s MB" % (st.st_size // 1_000_000)


FIXTURE_NAMES = (
    "_gate.py", "_launch_probe.py", "_browser.py", "_sync_fixtures.py",
    "_negative_control.py",
    # v1.2.120: Firecrawl v1 retires 2026-12-10; every /v1 call returns HTTP 410
    # after that. One call site per shipping source, and this is the only thing
    # that can tell a real endpoint regression from a reworded error string. No
    # closing parenthesis in this comment: _sync_fixtures.py parses the tuple with
    # a regex that stops at the first one.
    "test_firecrawl_v2.py",
    # v1.2.121: which mid-stream provider failures get the one automatic retry. The
    # owner hit a router 5xx that the keyword list missed, so the retry never fired.
    # The split matters as much as the widening - a 400/401/404 must still fail fast.
    "test_stream_retry.py",
    "_persist_child.py", "_restart_child.py",
    "_verify_sash.py", "_verify_grip.py", "_verify_composer.py", "_verify_clobber.py",
    "_verify_restart.py", "_verify_dragscroll.py", "_verify_geom.py", "_verify_filedlg.py",
    "_verify_sidebar.py", "_verify_promptpanel.py",
    "test_persistence.py", "test_shims_honest.py", "test_shell_render.py",
    "test_agent_hardening.py", "test_context_budget.py", "test_inspector_panel.py",
    "test_panel_render.py", "test_permissions_batch5.py", "test_chat_grouping.py",
    "test_grouping_render.py", "test_quote_c7.py", "test_edit_resend_c10.py",
    "test_shell_tab_c14.py", "test_agents_md_s3.py", "test_chat_bubbles.py",
    "test_colour_coding.py", "test_replay_colour.py", "test_chat_states_c12.py",
    "test_chat_titles_c11.py", "test_image_zoom_c15.py", "test_highlighting_c9.py",
    "test_plan_mode_b7.py", "test_subagents_b8.py",
    # v1.2.79: the frozen entry point, and the collapsed-drawer phantom gap.
    "test_frozen_entry.py", "test_drawer_gap.py",
    # v1.2.80: the four owner-requested panel/composer changes.
    "test_panel_polish.py",
    # Batch 11: the Live tab. The backend half drives REAL subprocesses - the streaming check cannot
    # be faked - and the render half is the only thing that can catch an inert signature term.
    "test_live_tab.py", "test_live_render.py",
    "test_long_url_c22.py",
    # v1.2.102: chat links. The renderer derives the href from the span, the page forwards the
    # click, and the app re-checks the scheme at the one call that reaches the OS. Four layers that
    # can each fail alone, so the suite asserts each separately - including that a missed wire would
    # NAVIGATE the webview away, which is why the handler is delegated on the container.
    "test_chat_links.py",
    # v1.2.104: compaction and handoff summaries must send thinking OFF. A reasoning model can
    # charge its whole completion budget to hidden thinking and return empty content, which is what
    # the empty-retry ladder was treating. Asserted on the SENT kwargs, because the bug is in what
    # was asked for, not in what came back.
    "test_summary_thinking_off.py",
    # v1.2.105: model residency and model-list failure reporting. The temporary server after the
    # ai-server board died sends NO residency field at all, so the app could not see its own loaded
    # model and the 404 self-heal could not repair a stale name. Pinned in both directions: the
    # dialect must be recognised, AND absence of a flag must not become 'loaded' for catalogues
    # like Ollama/LM Studio. The failures are driven for real (refused port, unresolvable host,
    # HTTP 401/404/429, non-JSON 200,
    # a non-list body and an empty list) rather than grepped.
    "test_model_residency.py",
    # v1.2.106: the Settings model browser, on RENDERED PIXELS. The backend suite proves which rows
    # exist; only a browser can prove the modal paints, centres on the viewport, colours its
    # 'no tools' pill (a class that does not exist renders as plain grey and every DOM assertion
    # still passes), filters, and writes the chosen id into the Model Name input.
    "test_model_browser_ui.py",
    # v1.2.108: the Connection panel - saved server/OpenRouter profiles, the
    # OpenRouter checkbox, the paste box. On PIXELS because an empty <select> and one
    # whose options failed to render look identical to any DOM assertion, and because
    # the secret rule (a saved profile's key must not ship with the list) is a
    # property of what is IN the page, which only the browser can report.
    "test_connection_profiles_ui.py",
    # v1.2.112: a saved profile must survive CLOSING AND REOPENING the settings window.
    # The owner reported it twice; the second time was a real bug (profile_save wrote the
    # child's default settings file instead of the store) that every existing suite missed
    # because their Api path happened to equal the module default. This suite FORCES the
    # two apart, which is the only way the bug is catchable at all.
    "test_profile_persistence.py",
    # v1.2.113: profiles must be visible AT OPEN, without needing a save first. The page
    # rendered before pywebview injected its bridge; the failed fetch was cached as [] and
    # [] is TRUTHY in JS, so the guard never retried. This suite boots with the bridge
    # ABSENT and injects it late - a suite that assumes the bridge already exists cannot
    # see the bug at all.
    "test_profiles_at_open.py",
    # v1.2.116: editing a saved profile. profile_save() was always an upsert, but nothing
    # remembered WHICH profile was loaded, so updating one meant retyping its exact name
    # and a typo silently created a duplicate. Pinned on rendered pixels: load -> change ->
    # Update writes back to the SAME profile and the count does not grow.
    "test_profile_edit_ui.py",
    # v1.2.83: the quote popover's anchor point. Placement can only be proven on painted geometry.
    "test_quote_anchor.py",
    # v1.2.84: C5 per-message meta, and the bubble corner rule. Both are computed-style/data checks
    # that a source grep cannot settle - the old seam rule was valid CSS and read fine either way.
    "test_c5_meta.py", "test_bubble_radius.py",
    # v1.2.92: composer spellcheck corrections. The browser half is the only thing that can
    # prove the ASYNC suggestion path - a source grep passes against a build where the
    # suggestions never arrive, and a synchronous DOM read does too.
    "test_spell_composer.py",
    # v1.2.84: the temp-debris sweeper. The gate IMPORTS this file for its sweep step, so a
    # cleanup script deleting it breaks the gate itself - the exact failure that destroyed the
    # original _gate.py. Protected for the same reason _launch_probe.py is.
    "_sweep_temp.py",
    # v1.2.86: the top-bar activity readout - owner reported the turn counter gone 2026-11-12.
    # No closing parenthesis in this comment: _sync_fixtures.py parses this tuple with a regex
    # that stops at the first one, which silently drops every name after it.
    "test_status_pill.py",
    # v1.2.87: welcome renders left, green project label, greeting never sent to the model.
    "test_welcome_role.py",
    # v1.2.89: the right-click menu and the indefinite question wait. The dialog half drives real
    # threads, so it is the only thing that can prove a wait is genuinely unbounded rather than
    # merely long.
    "test_ctxmenu_ask.py",
    # v1.2.90: an unanswered permission prompt must not be reported as a denial.
    "test_perm_timeout.py",
    # v1.2.90: the question modal that never rendered its option buttons - the plan-approval bug.
    # No closing parenthesis in this comment. _sync_fixtures.py parses this tuple with a regex that
    # stops at the first one, so a paren here silently drops every entry after it. Third time.
    "test_modal_buttons.py",
    # v1.2.91: the transcript must not be rebuilt on an identical push - that detached the
    # drag-selection anchor and made selecting text grab the whole chat. Node identity, not content.
    "test_transcript_stable.py",
    # v1.2.91: the dialog chime, and the menu surviving an auto-scrolling transcript.
    "test_chime_menu.py",
    # v1.2.96: 'Load earlier messages' in the web build. Drives a real 300-message chat
    # through the real WebApp, because the bug lived between the window calculation and the
    # sink - a hand-built buffer could not see it. Includes the Tk sink too, since a fix
    # that only satisfies one sink is the failure class this programme already has a suite about.
    "test_earlier_messages.py",
    # Owner rule 2026-11-13: working scratch belongs in <project>/_scratch/, never the root.
    "_tidy.py",
    # Batch 10. The backend half drives REAL subprocesses; the render half is what caught two
    # dead-code defects that read correctly in the source.
    #
    # WARNING: put no closing paren in ANY comment inside this literal. _sync_fixtures.py
    # grabs the list with a non-greedy character class that stops at the FIRST closing
    # paren, so one in a comment silently truncates the list - a comment containing one cost
    # nine fixtures their sync. The parser stays strict on purpose: relaxing it would only
    # hide the next occurrence.
    "test_background_b10.py", "test_background_render_b10.py",
    # D2/D3 prompt guard. Asserts properties a presence check would miss: the guard survives
    # the Prompt toggle, is byte-identical across settings, and reaches the model through
    # build_system_message rather than only landing in the file.
    "test_prompt_guard_d23.py",
    # B3 allowlist. Drives the real permission gate rather than the matcher, because the
    # security claims live in WHERE the check sits: Off must still win, and a broken list must
    # fall through to the modal.
    "test_shell_allowlist_b3.py",
    # The SOW verifiers are protected too: _gate.py itself was once destroyed by a cleanup bug and
    # could not be recovered, and these two are the only thing that checks the programme's own
    # claims. They are as irreplaceable as _negative_control.py, which was already listed.
    "_sow_verify.py", "_final_verify.py",
    "test_web_shell.py",
    "test_renderer_parity.py",
    "test_tool_chips.py", "test_elision.py", "test_search.py", "test_permission.py",
    "test_transcript_buffer.py",
    # v1.2.122: the sidebar selection mirror. load_chat() must leave the listbox
    # selection agreeing with current_chat_id, or rename/delete hit the wrong chat.
    "test_chat_selection_sync.py",
    # v1.2.123: the settings-store guard, queue coalescing, distinguishable failure, and the
    # bridge error contract. A corrupt settings file must be preserved rather than replaced by
    # defaults, an idempotent repaint must coalesce instead of accumulating behind a blocked
    # pump, and a failed mutator must surface its error instead of returning valid-looking state.
    "test_settings_guard_b1.py",
)


def check_fixtures(here=HERE, names=FIXTURE_NAMES):
    """The verification fixtures must exist AND match their copies in fixtures/.

    A buggy cleanup script deleted the original _gate.py on 2026-11-09 with no backup, and took
    _verify_dragscroll.py with it (that one survived only because a .bak happened to exist). The
    gate and the visual proofs are the thing between a change and a silent regression, so losing
    them is the worst-case deletion. fixtures/ is the copy the owner also carries off-disk.

    Two failure modes, both reported: a file missing from the tree (deleted - restore it) and a
    file that drifted from its copy (a stale backup protects nothing).
    """
    here = pathlib.Path(here)
    fix = here / "fixtures"
    if not fix.is_dir():
        return False, "fixtures/ missing - the gate has no backup to restore from"
    gone, drift = [], []
    for n in names:
        live, copy = here / n, fix / n
        if not live.is_file():
            if copy.is_file():
                gone.append(n)
            # Absent from both: not this check's problem (check_suites/compile catch a missing
            # suite), and a name the owner deliberately retired must not read as red.
            continue
        if not copy.is_file():
            drift.append("%s (no copy)" % n)
        elif live.read_bytes() != copy.read_bytes():
            drift.append(n)
    msgs = []
    if gone:
        msgs.append("DELETED, restore with: copy fixtures\\<name> . -> %s" % ", ".join(gone[:4]))
    if drift:
        msgs.append("drifted from fixtures/: %s" % ", ".join(drift[:4]))
    return (not msgs), "; ".join(msgs)


def parse_launch_probe(out):
    """Marker contract of _launch_probe.py. Kept as a pure function so --selftest can prove the
    parser rejects a failed launch instead of only ever seeing successes."""
    if "RESULT: OK" not in out:
        return False, [l for l in out.splitlines() if "RESULT" in l][:1] or ["no RESULT line"]
    if "Traceback" in out or "still left running" in out:
        return False, "traceback or leftover process"
    m = re.search(r"NEW windows:\s*(\d+)", out)
    if not m or int(m.group(1)) < 1:
        return False, "no window appeared"
    return True, ""


def parse_controls(out):
    """Verdict contract of _negative_control.py. Pure, so --selftest can feed it failures.

    Three ways a control pass could read green on a broken run, all rejected here:
      - no verdict line at all: the harness crashed mid-pass or was never invoked;
      - a nonzero misbehaviour count, or the PROBLEM marker;
      - ZERO controls ran. An emptied CONTROLS list prints "CONTROLS OK 0 control(s) misbehaved",
        which is a vacuous pass - the same shape as a suites directory containing no suites, which
        check_suites already refuses for exactly this reason.
    """
    m = re.search(r"(CONTROLS OK|PROBLEM)\s+(\d+) control\(s\) misbehaved", out)
    if not m:
        clue = [l for l in out.splitlines() if "Traceback" in l or "Error" in l][:1]
        return False, "no verdict line - the harness did not finish" + (
            " :: " + clue[0][:120] if clue else "")
    if m.group(1) == "PROBLEM" or int(m.group(2)):
        # Name them. The harness prints "tag: why" lines under the verdict, and a gate that reports
        # only a count makes the next step a re-run to find out what failed - the same evidence-
        # throwing-away mistake this file already documents for the suites step.
        i = out.rfind(m.group(0))
        names = [l.strip(" -") for l in out[i + len(m.group(0)):].splitlines()
                 if ":" in l and l.startswith("   ")]
        return False, "%d control(s) misbehaved%s" % (
            int(m.group(2)), "; " + ", ".join(n.split(":")[0].strip() for n in names[:6])
            if names else "")
    ran = len(re.findall(r"^\[c\d", out, re.M))
    if not ran:
        return False, "no control ran - an empty CONTROLS list passes vacuously"
    return True, "%d control(s) behaved" % ran


def check_controls(timeout=2400, parallel=0, changed=None):
    """Reintroduce every fixed bug in a temp copy and prove a suite still turns red for it.

    Wired in as a gate step 2026-11-10 on the owner's decision. It used to be PROTECTED by this gate
    (it is a fixture) but never RUN by it, so new controls sat unproven until someone remembered to
    invoke the file - which is precisely how the v1.2.61 white-header bug survived 32 green checks:
    the suites could not fail, and only a control can prove that they can. Cost, measured
    2026-12-03: 1852 s for the full sweep of 236 controls (~7.8 s each, standalone, 0 misbehaved),
    on top of 390 s for the 65 suites, i.e. ~37 min for the full gate - about 83% of
    the gate is this step. The `timeout` default is a measurement, not a guess: at the old 1800 s
    this step failed on its own wall clock while every control passed, so it could not have gone
    green whatever the code did. Most of the per-control cost is the suite run itself, which is the
    point; ~548 s of it used to be fresh() copying _scratch/_archive/_shots into every working copy
    (2.31 s -> 0.21 s per control once they are ignored). Raise the ceiling only with a fresh
    measurement recorded here. `--fast` skips it while iterating, never for a ship decision. The
    report now prints a per-step elapsed time, because a run this long with no progress output
    reads as a hang.
    """
    nc = HERE / "_negative_control.py"
    if not nc.is_file():
        return False, "_negative_control.py missing (it is a fixture, not scratch)"
    argv = [PY, str(nc)]
    if parallel > 1:
        argv.append("--parallel=%d" % parallel)
    if changed:
        argv.append("--changed=%s" % ",".join(changed))
    try:
        r = subprocess.run(argv, cwd=str(HERE), capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return False, "timed out after %d s" % timeout
    out = (r.stdout or "") + (r.stderr or "")
    ok, detail = parse_controls(out)
    if not ok:
        # Keep the raw sweep output. parse_controls can only ever summarise, and "1 control(s)
        # misbehaved" without the block that explains it means re-running 25 minutes to learn one
        # line. The suites step had exactly this bug and it cost days to diagnose once already.
        try:
            (HERE.parent / "_scratch" / "_controls_failures.txt").write_text(out, encoding="utf-8")
            detail += " | raw output: _scratch/_controls_failures.txt"
        except OSError:
            pass
    if changed or parallel > 1:
        # A scoped or pooled run is NOT the ship check, so the report says so in the line the human
        # reads. A green "negative controls" that quietly covered 75 of 237 is the worst possible
        # outcome of optimising this step.
        detail = ("SCOPED %s " % ",".join(changed) if changed else "") + \
                 ("pool %d " % parallel if parallel > 1 else "") + "| " + detail
    if not ok:
        # Keep the evidence, same rule as check_suites: a check that throws away its own output turns
        # a real regression into a flaky-test rumour.
        i = out.find("*** WRONG ***")
        if i < 0:
            i = out.find("Traceback")
        if i >= 0:
            detail += " :: " + " ".join(out[max(0, i - 260):i + 340].split())[:320]
    return ok, detail


def check_launch_probe():
    probe = HERE / "_launch_probe.py"
    if not probe.is_file():
        return False, "_launch_probe.py missing (it is a fixture, not scratch)"
    r = subprocess.run([PY, str(probe)], cwd=str(HERE), capture_output=True, text=True,
                       timeout=300, encoding="utf-8", errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    return parse_launch_probe(out)


# ── run ──────────────────────────────────────────────────────────────────────
def check_temp_debris(tmp=None, apply=True, max_age_h=None, stale_cap=50, prefixes=None,
                      canary=True):
    """Sweep stale throwaway profiles/scratch dirs out of %TEMP% (see _sweep_temp.py).

    Not a style check - this is the one that keeps the drive from filling up. Harness scripts
    mint a temp dir per run and per check; the debris measured 8,500 dirs / 5.2 GB on
    2026-11-12, and a full drive is what makes an unrelated control fail mysteriously (that
    has already cost hours here). So the gate reclaims on every pass instead of trusting 38
    scripts to clean up after themselves.

    Fails when the sweep cannot run, or when more than `stale_cap` stale dirs survive it - a
    broken prefix match or a broken delete path both look exactly like "nothing to do", so
    silence is not evidence. `prefixes` lets the selftest own its fixture prefixes instead of
    depending on what the tree happens to mint.

    `canary` closes the remaining hole: a matcher that matches NOTHING also reports
    "0 stale, 0 survived" and would pass forever on a clean tree. So the step mints one dir
    per real owned prefix in a private scratch dir, backdates it, and requires the scan to
    target every one. That makes the step self-proving whether or not there happens to be
    debris to reclaim.
    """
    try:
        import _sweep_temp as ST
    except Exception as e:
        return False, "_sweep_temp.py unusable: %s: %s" % (type(e).__name__, e)
    kw = {}
    if tmp is not None:
        kw["tmp"] = pathlib.Path(tmp)
    if prefixes is not None:
        kw["prefixes"] = set(prefixes)
    # None = the module's real floor. It must NOT default to 0.0 here: 0.0 means "everything,
    # including a dir created this instant", which would delete the live scratch dirs of any
    # suite or app instance running alongside the gate - and the step's own label advertises
    # the 24h floor, so a 0.0 default would also make that label a lie.
    if max_age_h is None:
        try:
            max_age_h = ST.MAX_AGE_H
        except Exception:
            max_age_h = 24.0
    try:
        r = ST.sweep(apply=apply, max_age_h=max_age_h, **kw)
    except Exception as e:
        return False, "sweep raised %s: %s" % (type(e).__name__, e)
    if not r.get("ok"):
        return False, str(r.get("detail"))
    left = r.get("stale", 0) - r.get("removed", 0)
    if left > stale_cap:
        return False, ("%d stale dirs survived the sweep (cap %d) - "
                       "prefix match or delete path is broken: %s"
                       % (left, stale_cap, r.get("detail")))
    if canary:
        ok, det = _sweep_canary(ST, prefixes)
        if not ok:
            return False, det
        return True, "%s | canary %s" % (r.get("detail"), det)
    return True, r.get("detail")


def _sweep_canary(ST, prefixes=None):
    """Mint a backdated dir per owned prefix and require the scan to target it."""
    import os
    import tempfile
    import time
    try:
        prefs = sorted(set(prefixes) if prefixes is not None else ST.owned_prefixes())
    except Exception as e:
        return False, "prefix table unreadable: %s: %s" % (type(e).__name__, e)
    if not prefs:
        return False, "prefix table is empty - the sweep could never match anything"
    probe = pathlib.Path(tempfile.mkdtemp(prefix="gatecanary_"))
    try:
        old = time.time() - 48 * 3600
        for pref in prefs:
            (probe / (pref + "canary00")).mkdir()
            os.utime(probe / (pref + "canary00"), (old, old))
        victims, _recent, _foreign = ST.scan(sizes=False, max_age_h=1.0, tmp=probe,
                                             prefixes=set(prefs))
        missed = len(prefs) - len(victims)
        if missed:
            return False, ("canary: %d/%d minted dirs NOT matched by the sweep "
                           "(name regex or prefix table broken)" % (missed, len(prefs)))
        return True, "%d/%d prefixes matched" % (len(victims), len(prefs))
    except Exception as e:
        return False, "canary raised %s: %s" % (type(e).__name__, e)
    finally:
        try:
            shutil.rmtree(probe)
        except OSError:
            pass


def _sweep_temp_age_label():
    try:
        import _sweep_temp as ST
        return "older than %gh" % ST.MAX_AGE_H
    except Exception:
        return "stale"


def check_scratch_hygiene(root=None):
    """Fail when working scratch sits in a project root (owner rule, 2026-11-13).

    Probes, one-shot scripts and their .txt/.log outputs piled up next to the code: **354
    unreferenced files / 15.7 MB** in deskpilot_web, discovered only because free space had
    dropped. The rule is that they go in `<project>/_scratch/`. A rule with no check behind it is
    what produced those 354 files, so this enforces it rather than trusting memory.
    """
    # Delegates to _tidy.scratch_in_root() rather than keeping its own allowlist. A hardcoded list
    # here flagged ANY underscore file - including a one-shot tool another file genuinely calls -
    # and the two definitions would drift. Sharing the classifier means `py -3 _tidy.py --apply`
    # always makes this pass, by construction.
    base = pathlib.Path(root) if root else HERE
    try:
        import _tidy
    except Exception as e:
        return False, "_tidy.py unusable: %s: %s" % (type(e).__name__, e)
    if not base.is_dir():
        return False, "cannot read %s: not a directory" % base
    try:
        bad = _tidy.scratch_in_root(base, extra_keep=FIXTURE_NAMES)
    except Exception as e:
        return False, "scratch_in_root raised %s: %s" % (type(e).__name__, e)
    if bad:
        return False, ("%d scratch file(s) in %s - move them to _scratch/ "
                       "(py -3 _tidy.py): %s" % (len(bad), base.name, ", ".join(bad[:8])))
    return True, "root clean (no unreferenced scratch)"


def run_all(fast=False, parallel=0, changed=None, cparallel=0):
    srcs = [HERE / n for n in ("deskpilot.py", "web_main.py", "web_shim.py", "web_dialogs.py",
                               "transcript_html.py", "transcript_buffer.py") if (HERE / n).is_file()]
    # ⚠ The harness and the suites are compiled too. They used to be excluded, so a syntax error in
    # _negative_control.py or a test file was only discovered when that step ran - minutes later,
    # and after the suites had already been executed against a broken tree. It cost three separate
    # debugging detours in one session (a missing comma between CONTROLS tuples parses as a call to
    # a tuple). py_compile on ~50 small files is well under a second; the failure it prevents is
    # not.
    srcs += [p for p in sorted(HERE.glob("_*.py")) if p.is_file()]
    srcs += sorted(HERE.glob("test_*.py"))
    report("compile all modules + harness + suites (-W error)", *check_compiles(srcs))
    for name in ("web_ui.html",):
        report("JS syntax (%s)" % name, *check_js(HERE / name))
        report("CSS comments closed (%s)" % name, *check_css_comments(HERE / name))
    report("bridge completeness (page calls -> Api)", *check_bridge(HERE / "web_ui.html",
                                                                    HERE / "web_main.py"))
    report("no `is threading.main_thread()` comparisons remain",
           *check_no_main_thread_asserts([HERE / n for n in ("web_main.py", "web_shim.py")]))
    report("test suites", *check_suites(HERE, parallel=parallel))
    if fast:
        # Skippable for iteration, but announced rather than silent: a green "10/10" that quietly
        # omitted the controls step is how this file's own history keeps producing false confidence.
        print("SKIP  negative controls (--fast) - run the full gate before shipping")
    else:
        report("negative controls (every fixed bug still turns a suite red)",
               *check_controls(parallel=cparallel or parallel, changed=changed))
    report("working copy untouched (%s)" % PARENT_APP_SHA, *check_parent_untouched())
    report("live chat store intact", *check_live_store())
    report("launch probe (window + no traceback + clean exit)", *check_launch_probe())
    report("verification fixtures present and current", *check_fixtures())
    report("temp debris swept (%s)" % _sweep_temp_age_label(), *check_temp_debris())
    report("no scratch in the project root", *check_scratch_hygiene())

    fails = [n for n, ok, _d, _e in results if not ok]
    total = sum(e for _n, _ok, _d, e in results)
    # Say it at the bottom too, where the verdict is, because this line is the one that gets quoted
    # into a commit message. But be accurate about WHICH optimisation weakens the run: --changed
    # really did skip work, while --parallel ran every suite and every control and merely overlapped
    # them. Crying "not the ship check" about a complete run teaches people to distrust the banner
    # - and then it stops protecting anything.
    if changed:
        print("*** THIS RUN WAS NOT THE FULL SHIP CHECK: controls scoped to %s "
              "(a subset ran). Run the bare gate before shipping."
              % ", ".join(changed))
    elif parallel > 1:
        print("Full coverage, run concurrently (pool %d): all %d suites and all controls ran; "
              "anything that failed was re-checked on a quiet machine first."
              % (parallel, len(list(HERE.glob("test_*.py")))))
    print("=" * 78)
    print("%d/%d gates green%s  (%.0f s total)" % (len(results) - len(fails), len(results),
                                                  "" if not fails else "  FAILED: " + ", ".join(fails),
                                                  total))
    slow = sorted(results, key=lambda r: -r[3])[:3]
    print("slowest: %s" % "; ".join("%s %.0fs" % (n[:44], e) for n, _o, _d, e in slow))
    return 1 if fails else 0


# ── selftest: every check must FAIL on broken input ──────────────────────────
def _sweep_scan(swept, max_age_h, prefixes):
    import _sweep_temp as ST
    return ST.scan(sizes=False, max_age_h=max_age_h,
                   tmp=pathlib.Path(swept), prefixes=set(prefixes))


def run_selftest():
    """Proves the gate is falsifiable. Each case builds bad input in a temp dir and asserts the
    corresponding check reports failure. A check that passes its own negative control is
    reported as BROKEN - which is the whole point of running this after rebuilding the file."""
    print("=== SELFTEST: every check must pass good input AND reject broken input ===")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="gateself_"))
    bad = []

    def expect_pass(label, ok, detail):
        # Positive controls matter as much as negative ones. Without them a check that fails on
        # EVERYTHING (which is what the os.devnull bug produced) sails through a negatives-only
        # selftest and then reports red forever in real runs.
        verdict = "ok" if ok else "BROKEN - rejected good input"
        print("   %-46s %s  %s" % (label, verdict, str(detail)[:70]))
        if not ok:
            bad.append(label)

    def expect_fail(label, ok, detail):
        verdict = "ok" if not ok else "BROKEN - accepted bad input"
        print("   %-46s %s  %s" % (label, verdict, str(detail)[:70]))
        if ok:
            bad.append(label)

    good = tmp / "good.py"
    good.write_text('x = 1\nprint(x)\n', encoding="utf-8")
    expect_pass("compile: valid module accepted", *check_compiles([good]))

    p = tmp / "broken.py"
    p.write_text('x = 1\nprint("unterminated\n', encoding="utf-8")
    expect_fail("compile: syntax error", *check_compiles([p]))

    p2 = tmp / "escape_warn.py"
    p2.write_text('"""doc with \\d escape."""\n', encoding="utf-8")
    expect_fail("compile: SyntaxWarning as error", *check_compiles([p2]))

    passing = tmp / "suites_pass"
    passing.mkdir()
    (passing / "test_ok.py").write_text('print("ok")\n', encoding="utf-8")
    expect_pass("suites: a passing suite accepted", *check_suites(passing))

    empty = tmp / "suites_empty"
    empty.mkdir()
    expect_fail("suites: none present", *check_suites(empty))

    failing = tmp / "suites_fail"
    failing.mkdir()
    (failing / "test_x.py").write_text('import sys\nprint("FAIL boom")\nsys.exit(1)\n', encoding="utf-8")
    expect_fail("suites: a failing suite", *check_suites(failing))

    # The pooled path must fail on the SAME input the serial path fails on. Without this, a pool
    # that swallows exceptions (or drops results) would report green forever and nothing else here
    # would notice - the exact vacuous-pass shape this file documents over and over.
    expect_fail("suites: a failing suite, POOLED", *check_suites(failing, parallel=4))
    expect_pass("suites: passing suites, POOLED", *check_suites(passing, parallel=4))

    # A suite that PRINTS a traceback but exits 0 - the shape check_suites' Traceback scan
    # exists for. The first version of this case ran a file that actually exited 1, so it
    # exercised the rc branch and never touched the scan it claimed to test.
    quiet = tmp / "suites_quiet"
    quiet.mkdir()
    (quiet / "test_fake.py").write_text(
        'print("Traceback (most recent call last):")\nprint("RuntimeError: hidden")\n',
        encoding="utf-8")
    expect_fail("suites: traceback printed with rc 0", *check_suites(quiet))

    h = tmp / "bad.js.html"
    h.write_text("<script>const a = ;</script>", encoding="utf-8")
    expect_fail("JS: syntax error", *check_js(h))

    goodh = tmp / "good.html"
    goodh.write_text("<style>/* closed */ .a{color:red}</style><script>var a=1;</script>",
                     encoding="utf-8")
    expect_pass("JS: valid script accepted", *check_js(goodh))
    expect_pass("CSS: balanced comments accepted", *check_css_comments(goodh))


    c = tmp / "unclosed.html"
    c.write_text("<style>/* open .a{color:red}\n.b{margin:0}</style>", encoding="utf-8")
    expect_fail("CSS: unterminated comment", *check_css_comments(c))

    # The Api fixture is built FIRST: an earlier revision put the positive control above this
    # assignment and the selftest died with NameError before any bridge case ran.
    wm = tmp / "api.py"
    wm.write_text("class Api:\n    def other(self):\n        pass\n", encoding="utf-8")

    goodb = tmp / "bridge_ok.html"
    # Double quotes deliberately: the pattern only recognises call("name"), and single quotes
    # here made this positive control pass by detecting ZERO calls - a vacuous green.
    # Triple-single-quote form: the previous revision's \\" escapes wrote literal backslashes
    # into the file, so the pattern saw `call(\"` and matched nothing.
    goodb.write_text('''<button onclick="call("other")">x</button>''', encoding="utf-8")
    expect_pass("bridge: matching method accepted", *check_bridge(goodb, wm))

    blind = tmp / "bridge_blind.html"
    blind.write_text('''<button onclick="call('other')">x</button>''', encoding="utf-8")
    expect_fail("bridge: unparseable call syntax is not silently OK", *check_bridge(blind, wm))

    hm = tmp / "missing_call.html"
    hm.write_text('<button onclick="call(\"no_such_method\", 1)">x</button>', encoding="utf-8")
    expect_fail("bridge: page calls a missing method", *check_bridge(hm, wm))

    hm2 = tmp / "no_api.html"
    hm2.write_text('<button onclick="call(\"anything\")">x</button>', encoding="utf-8")
    wm2 = tmp / "noapi.py"
    wm2.write_text("class WebApp:\n    pass\n", encoding="utf-8")
    expect_fail("bridge: no class Api at all", *check_bridge(hm2, wm2))

    mt = tmp / "mainthread.py"
    mt.write_text("if threading.main_thread() is threading.main_thread():\n    pass\n", encoding="utf-8")
    expect_fail("threading.main_thread comparison", *check_no_main_thread_asserts([mt]))

    orig = pathlib.Path(PARENT_APP)
    fake = tmp / "edited_app.py"
    fake.write_bytes(orig.read_bytes() + b"\n# touched\n")
    expect_fail("working copy: modified file", *check_parent_untouched(fake))
    expect_fail("working copy: missing file", *check_parent_untouched(tmp / "nope.py"))

    nul = tmp / "nulstore.json"
    nul.write_bytes(b"\x00" * 2_000_000)
    expect_fail("live store: NUL-run crash signature", *check_live_store(nul))
    tiny = tmp / "tiny.json"
    tiny.write_text("{}", encoding="utf-8")
    expect_fail("live store: truncated to nothing", *check_live_store(tiny))

    fixdir = tmp / "fixok"   # positive control first: a check that fails on everything is broken
    (fixdir / "fixtures").mkdir(parents=True)
    (fixdir / "a.py").write_text("a\n", encoding="utf-8")
    (fixdir / "fixtures" / "a.py").write_text("a\n", encoding="utf-8")
    expect_pass("fixtures: matching copy accepted", *check_fixtures(fixdir, ("a.py",)))
    expect_fail("fixtures: no fixtures/ dir at all",
                *check_fixtures(tmp / "nofixtures", ("a.py",)))

    deleted = tmp / "fixdel"
    (deleted / "fixtures").mkdir(parents=True)
    (deleted / "fixtures" / "a.py").write_text("a\n", encoding="utf-8")
    expect_fail("fixtures: file deleted from the tree", *check_fixtures(deleted, ("a.py",)))

    stale = tmp / "fixstale"
    (stale / "fixtures").mkdir(parents=True)
    (stale / "a.py").write_text("a\n", encoding="utf-8")
    (stale / "fixtures" / "a.py").write_text("a-changed\n", encoding="utf-8")
    expect_fail("fixtures: backup drifted from the live file", *check_fixtures(stale, ("a.py",)))

    nocopy = tmp / "fixnocopy"
    (nocopy / "fixtures").mkdir(parents=True)
    (nocopy / "a.py").write_text("a\n", encoding="utf-8")
    expect_fail("fixtures: live file has no backup copy", *check_fixtures(nocopy, ("a.py",)))

    good_ctl = ("[c1_x] a bug is reintroduced\n"
                "   test_a.py -> red (1 failed)  expected red   OK\n"
                "\nCONTROLS OK  0 control(s) misbehaved\n")
    expect_pass("controls: a behaved control accepted", *parse_controls(good_ctl))
    expect_fail("controls: verdict line but nothing ran (empty CONTROLS)",
                *parse_controls("\nCONTROLS OK  0 control(s) misbehaved\n"))
    expect_fail("controls: a control misbehaved",
                *parse_controls("[c1_x] label\n   test_a.py -> green  expected red   *** WRONG ***\n"
                                "\nPROBLEM  1 control(s) misbehaved\n"))
    expect_fail("controls: harness died before the verdict",
                *parse_controls("[c1_x] label\nTraceback (most recent call last):\n"))
    expect_fail("controls: the file is missing",
                *check_controls_missing(tmp / "nope.py"))

    expect_fail("launch probe: RESULT FAIL line", *parse_launch_probe(
        'NEW windows: 1\nRESULT: FAIL (rc=1)\nEXITED'))
    expect_fail("launch probe: no window", *parse_launch_probe(
        "NEW windows: 0\nRESULT: OK\nEXITED"))
    expect_fail("launch probe: traceback", *parse_launch_probe(
        "NEW windows: 2\nTraceback (most recent call last):\nRESULT: OK\nEXITED"))
    expect_fail("launch probe: leftover process", *parse_launch_probe(
        "NEW windows: 1\nstill left running: pid 9\nRESULT: OK\nEXITED"))

    # scratch hygiene: the rule is only real if the check can fail. A clean root must pass and a
    # root holding one probe file must not - and the allowlist must not swallow everything.
    hy = tmp / "hygiene"
    hy.mkdir(parents=True)      # the first selftest run died on FileNotFoundError writing into it
    (hy / "test_ok.py").write_text("x", encoding="utf-8")
    (hy / "web_ui.html").write_text("x", encoding="utf-8")
    (hy / "Run DeskPilot Web.cmd").write_text("x", encoding="utf-8")
    expect_pass("hygiene: tests, shipped files and launchers are not scratch",
                *check_scratch_hygiene(root=hy))
    (hy / "_probe12.py").write_text("x", encoding="utf-8")
    expect_fail("hygiene: a probe script in the root is flagged",
                *check_scratch_hygiene(root=hy))
    (hy / "web_ui.html.pre-zzz").write_text("x", encoding="utf-8")
    expect_fail("hygiene: an unreferenced .pre- backup in the root is flagged",
                *check_scratch_hygiene(root=hy))
    # An allowlisted underscore tool must not be flagged - but that has to be tested in a CLEAN
    # directory. The first version added _gate.py to the same dir that still held _probe12.py and
    # the backup, so the check correctly reported leftover scratch and the case "failed" on a
    # check that was working. A negative control that shares a fixture with positives proves
    # nothing about the thing it is naming.
    hy2 = tmp / "hygiene2"
    hy2.mkdir(parents=True)
    (hy2 / "_gate.py").write_text("x", encoding="utf-8")
    (hy2 / "_tidy.py").write_text("x", encoding="utf-8")
    expect_pass("hygiene: an allowlisted underscore tool alone is clean",
                *check_scratch_hygiene(root=hy2))
    # A file another file actually references is NOT scratch, however scratch-named it looks. This
    # is the case that guards against the tool eating something load-bearing.
    hy3 = tmp / "hygiene3"
    hy3.mkdir(parents=True)
    (hy3 / "_keepme.py").write_text("x", encoding="utf-8")
    (hy3 / "test_ref.py").write_text("the gate runs _keepme.py first", encoding="utf-8")
    expect_pass("hygiene: a referenced underscore file is left alone",
                *check_scratch_hygiene(root=hy3))
    expect_fail("hygiene: a missing root is reported, not skipped",
                *check_scratch_hygiene(root=hy / "nope"))

    # temp sweep: must reclaim OUR stale dirs and leave everything else alone. The fixture
    # owns its prefixes - if it relied on the real prefix table, a fixture prefix nobody
    # mints would make every case below vacuously pass.
    sweept = tmp / "sweep"
    sweept.mkdir()
    FPREF = ("zzowned_",)
    (sweept / "zzowned_aaaaaaaa").mkdir()
    (sweept / "zzowned_bbbbbbbb").write_text("x")           # a file, not a dir
    (sweept / "notours_aaaaaaaa").mkdir()                    # prefix not in FPREF
    (sweept / "zzowned_cccccccc").mkdir()                    # fresh -> recent
    import os as _os
    import time as _time
    old = _time.time() - 48 * 3600
    _os.utime(sweept / "zzowned_aaaaaaaa", (old, old))
    _os.utime(sweept / "notours_aaaaaaaa", (old, old))
    FLOOR = 1.0        # stale = older than 1h: the 48h dirs qualify, a just-made dir does not,
                       # with a ~3600x margin. max_age_h=0.0 would NOT work here - it means
                       # "everything, including dirs created this instant".
    # Order matters: scan and the apply=False cases run BEFORE anything is deleted, because
    # they assert on the tree as built. A positive control here must use apply=False - with
    # apply=True it would sweep the stale dir and leave nothing for the cases below.
    _v, _r, _f = _sweep_scan(sweept, FLOOR, FPREF)
    expect_pass("sweep: foreign prefix and non-dirs never targeted",
                # _f counts foreign DIRECTORIES only - a plain file is skipped before the
                # prefix check, so it is neither victim nor foreign. That the file survives is
                # asserted after the sweep below.
                [p.name for p, _, _ in _v] == ["zzowned_aaaaaaaa"] and _f == 1 and _r == 1,
                "victims=%s foreign=%d recent=%d" % ([p.name for p, _, _ in _v], _f, _r))
    expect_pass("sweep: nothing stale above every fixture age accepted",
                *check_temp_debris(tmp=sweept, apply=False, max_age_h=72.0,
                                   prefixes=FPREF))
    expect_fail("sweep: stale dirs left in place (apply=False) is a failure",
                *check_temp_debris(tmp=sweept, apply=False, max_age_h=FLOOR,
                                   stale_cap=0, prefixes=FPREF))
    expect_pass("sweep: stale owned dir reclaimed",
                *check_temp_debris(tmp=sweept, apply=True, max_age_h=FLOOR,
                                   prefixes=FPREF))
    # After a real sweep: the stale owned dir is gone, and the fresh owned dir, the foreign
    # dir and the plain FILE all survive. (Order matters - this must run after the sweep,
    # which is also what proves the sweep actually deleted something.)
    expect_pass("sweep: stale gone; fresh, foreign and non-dirs survive",
                not (sweept / "zzowned_aaaaaaaa").exists()
                and (sweept / "zzowned_cccccccc").is_dir()
                and (sweept / "notours_aaaaaaaa").is_dir()
                and (sweept / "zzowned_bbbbbbbb").is_file(),
                "gone=%s" % (not (sweept / "zzowned_aaaaaaaa").exists()))
    # A delete path that silently fails is the dangerous bug: it reports "0 removed", exactly
    # what a tree with nothing to do reports. Simulated by breaking rmtree, because no OS-level
    # trick here is deterministic - chmod 0o444 does NOT stop shutil (it clears the attribute),
    # and an open handle depends on another process cooperating. This is the only case that
    # proves the survival check can fire at all.
    import _sweep_temp as _ST
    (sweept / "zzowned_eeeeeeee").mkdir()
    _os.utime(sweept / "zzowned_eeeeeeee", (old, old))
    _real_rmtree = _ST.shutil.rmtree

    def _refuse(path, *a, **k):
        raise PermissionError(13, "simulated lock", str(path))

    _ST.shutil.rmtree = _refuse
    try:
        expect_fail("sweep: stale dir that survives deletion exceeds the cap",
                    *check_temp_debris(tmp=sweept, apply=True, max_age_h=FLOOR,
                                       stale_cap=0, prefixes=FPREF))
    finally:
        _ST.shutil.rmtree = _real_rmtree
    expect_pass("sweep: same survival within the cap is tolerated",
                *check_temp_debris(tmp=sweept, apply=True, max_age_h=FLOOR,
                                   stale_cap=50, prefixes=FPREF))
    # A missing/unreadable temp root must FAIL, not report "nothing to do": that is exactly
    # how the %LOCALAPPDATA% bug hid itself, and a green no-op is the worst possible outcome.
    expect_fail("sweep: a missing temp root is a failure, not nothing-to-do",
                *check_temp_debris(tmp=sweept / "gone", apply=True, max_age_h=FLOOR,
                                   prefixes=FPREF))
    expect_fail("sweep: a temp root that is a FILE is a failure, not nothing-to-do",
                *check_temp_debris(tmp=sweept / "zzowned_bbbbbbbb", apply=True,
                                   max_age_h=FLOOR, prefixes=FPREF))

    print("\n%s" % ("SELFTEST PASSED - every check can fail" if not bad
                    else "SELFTEST FAILED - checks that cannot detect breakage: %s" % bad))
    return 1 if bad else 0


def check_controls_missing(path):
    """The missing-file branch of check_controls, reachable from --selftest without running a 200 s
    pass just to prove one `is_file()` guard works."""
    return (False, "%s missing (it is a fixture, not scratch)" % pathlib.Path(path).name) \
        if not pathlib.Path(path).is_file() else (True, "present")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(run_selftest())
    # v1.2.125: DEFAULT PARALLELISM IS NOW ON. It used to default to 0 (serial), which made a
    # routine post-edit gate cost ~39 minutes and was the single biggest drag on shipping a
    # small change. Measured on this 12-core box 2026-12-03: suites serial 390 s -> pool of 8
    # in 148 s; the controls dominate the rest. Coverage is IDENTICAL - the same suites and the
    # same controls run - they simply stop queueing behind each other on 11 idle cores.
    #
    # The load-sensitive suites are already excluded from the pool by check_suites (they run
    # solo afterwards); that split is what makes a parallel default safe here. Do not raise this
    # past 8 without re-measuring: above the pool size the box starts losing timing assertions.
    # --serial restores the old behaviour for bisecting a suspected flake.
    _par = 0 if "--serial" in sys.argv else 8
    # v1.2.125: measured, not assumed - a controls pool of 16 was SLOWER than 8
    # (90.6 s vs 83.9 s on an 18-control subset), because each control is a full suite
    # run and the box saturates. Keep 8; --cparallel exists only for a bigger machine.
    _cpar = 0 if "--serial" in sys.argv else 8
    for _a in sys.argv[1:]:
        if _a.startswith("--parallel"):
            _par = int(_a.split("=", 1)[1]) if "=" in _a else 8
        if _a.startswith("--cparallel"):
            _cpar = int(_a.split("=", 1)[1]) if "=" in _a else 8
    _chg = None
    for _a in sys.argv[1:]:
        if _a.startswith("--changed"):
            _chg = [x.strip() for x in _a.split("=", 1)[1].split(",") if x.strip()] if "=" in _a else []
    sys.exit(run_all(fast="--fast" in sys.argv, parallel=_par, changed=_chg,
                     cparallel=_cpar))
