# -*- coding: utf-8 -*-
r"""NEGATIVE CONTROLS: put each bug back and prove the new suite catches it.

Batch 0 exists because a green gate meant nothing while the sidebar was broken. So "the new tests
pass" is not the claim worth making - "the new tests FAIL when the bug returns" is. A suite that
cannot fail is exactly what we lost a night to.

Each control runs in its OWN throwaway copy of the shell. The first version patched one copy and
tried to restore it between controls; that both leaked state between controls (control 4 would have
reported "CAUGHT" while still red from control 3) and needed a restore anchor, and `        return
800` is a substring of `            return 800`, so the restore matched 3 times and aborted. A
fresh copy per control makes both problems unrepresentable.

The real tree is never modified - only copies under %TEMP%.
"""
import io, sys, os, re, shutil, subprocess, pathlib, tempfile, time
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SRC = pathlib.Path(__file__).resolve().parent
ROOT = pathlib.Path(tempfile.mkdtemp(prefix="negctl_"))
env = dict(os.environ)
env["PYTHONIOENCODING"] = "utf-8"


def fresh(tag):
    d = ROOT / tag
    shutil.copytree(str(SRC), str(d), ignore=shutil.ignore_patterns(
        "fixtures", "__pycache__", "*.pre-*", "*.bak", "generated_images", "_*.txt",
        # v1.2.122: these were NOT ignored, so every control copied them. Measured:
        # 2.31 s and 51.9 MB per control, 548 s of pure copying across 237 controls -
        # which is what blew the gate's 1800 s controls budget. None of it is app
        # source and no suite reads it (_shots: zero references anywhere; _scratch and
        # _archive appear only in _gate.py/_tidy.py comments, and those run against the
        # real root, never against a working copy). Ignoring them also stops the sweep
        # cost from tracking how much scratch the last session happened to leave behind.
        "_scratch", "_archive", "_shots", "backups", "ledger"))
    return d


def run(d, name):
    p = subprocess.run([sys.executable, str(d / name)], cwd=str(d), env=env,
                       capture_output=True, text=True, timeout=900,
                       encoding="utf-8", errors="replace")
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    fails = [l.strip() for l in out.splitlines() if l.startswith("FAIL")]
    summ = [l.strip() for l in out.splitlines() if "passed," in l]
    return p.returncode, fails, summ, out


def caught(rc, fails, summ, out=""):
    """Did the suite actually FAIL, as opposed to the process dying?

    rc != 0 is not evidence. A suite killed by 0xC0000409 (Chromium fastfailing when the box runs
    out of headroom) exits nonzero WITHOUT printing anything at all, so a control expecting red
    would be scored OK: the bug was never caught, the machine just hiccuped. That is a false proof,
    which is the one thing this file exists to prevent.

    Three kinds of real evidence, because the suites do not all report the same way:
      - a FAIL line;
      - a non-zero "N failed" in the suite's own summary;
      - a Traceback. This one is NOT optional. test_subagents_b8.py, test_permissions_batch5.py,
        test_chat_titles_c11.py and test_agents_tab_b8.py signal a broken build by DYING - the
        browser assertion script throws ("Cannot read properties of null (reading 'click')") before
        any FAIL line is printed. Demanding a FAIL line called 9 genuine catches "no evidence" and
        turned them into gate failures. Measured: a hard abort prints no Traceback, so this stays a
        discriminator rather than a rubber stamp.
    """
    if not rc:
        return False
    if fails or "Traceback" in out:
        return True
    return any(re.search(r"\b([1-9]\d*) failed", s) for s in summ)


def break_it(d, rel, old, new, label, sink=None):
    """Apply one control to one working copy. Returns True only if the anchor matched exactly once.

    `sink` collects the report lines instead of printing them, so a pool can emit each control as
    one block. The anchor rule lives HERE and nowhere else - it used to be copied into
    one_control(), and two copies of "must match exactly once" is how one of them drifts.
    """
    def say(line):
        # print() supplies the newline; a list does not, so the sink has to or every collected line
        # joins onto the previous one.
        if sink is None:
            print(line)
        else:
            sink.append(line + "\n")

    p = d / rel
    t = p.read_bytes().decode("utf-8")
    n = t.count(old)
    if n != 1:
        say("   ABORT: anchor matched %d - control is not isolated" % n)
        return False
    p.write_bytes(t.replace(old, new).encode("utf-8"))
    say("   broke: %s" % label)
    return True


# Suites that do NOT survive running alongside other suites. Measured 2026-12-03 in a pool of 8
# over all 65: test_profile_edit_ui.py and test_subagents_b8.py died with 0xC0000409 (Chromium
# fastfail under memory pressure - 24 GB box, 35 of the 65 suites launch a browser) and
# test_live_tab.py lost one timing assertion. All three pass solo. They are not flaky, they are
# load-sensitive, so they get a serial lane instead of looser assertions. If you are about to
# delete an entry here to make a parallel run faster, run the pilot first:
#     py -3 _negative_control.py --parallel 8
SERIAL_SUITES = ("test_profile_edit_ui.py", "test_subagents_b8.py", "test_live_tab.py",
                 "test_permissions_batch5.py", "test_plan_mode_b7.py", "test_background_b10.py",
                 "test_agents_background_b.py", "test_agents_employees_d.py",
                 "test_agents_hung_e.py")


def anchors_ok(controls):
    """Which controls can still be applied to the CURRENT tree, in milliseconds.

    A control is only meaningful if its anchor still matches EXACTLY ONCE; break_it() already
    enforces that, but it enforces it after paying for a fresh copy plus a whole suite run. The
    count is done on RAW BYTES for exactly that reason: deskpilot.py is CRLF and multi-line
    anchors are written with literal \\r\\n, so read_text() normalises them away and reports 0
    matches for 17 perfectly good controls. A pre-check built on read_text() would have skipped
    those 17 silently, which is the vacuous-pass shape this file keeps documenting.
    """
    cache = {}
    live, dead = [], []
    for c in controls:
        brk = c[1]
        if not brk:
            live.append(c)
            continue
        rel, old = brk[0], brk[1]
        if rel not in cache:
            p = SRC / rel
            cache[rel] = p.read_bytes().decode("utf-8") if p.is_file() else ""
        (live if cache[rel].count(old) == 1 else dead).append(c)
    return live, dead


def one_control(tag, brk, suite, want, why, solo_retry=True):
    """Run one control and return (tag, ok, text_block, needs_quiet_re_run).

    Returns one string instead of printing so a pool can emit each control's lines as a block rather
    than interleaving three threads mid-sentence.

    needs_quiet_re_run is True when the suite process died WITHOUT failing an assertion. It is NOT
    retried here: a retry inside the pool runs while the other workers are still live, so it would
    not be a quiet re-run and could not tell load from a genuine no-evidence condition. The runner
    retries these after the pool drains, on an idle machine, and scores them there.
    """
    out = []
    d = fresh(tag)
    try:
        if brk:
            rel, old, new, label = brk
            out.append("[%s] %s\n" % (tag, label))
            if not break_it(d, rel, old, new, label, sink=out):
                return tag, False, "".join(out), False
        else:
            out.append("[%s] baseline\n" % tag)
        try:
            rc, fails, summ, out2 = run(d, suite)
        except subprocess.TimeoutExpired:
            return tag, False, "".join(out) + "   %s -> TIMEOUT\n" % suite, False
        if rc and not caught(rc, fails, summ, out2):
            if solo_retry:
                return tag, False, "".join(out), True
            return tag, False, "".join(out) + \
                "   *** NOT PROVEN: %s exits %d with no failed assertion, alone too\n" % (suite, rc), False
        got = "red" if rc != 0 else "green"
        verdict = "OK" if got == want else "*** WRONG ***"
        out.append("   %s -> %s (%s)  expected %s   %s\n"
                   % (suite, got, "; ".join(summ)[:60], want, verdict))
        for f in fails[:3]:
            out.append("      %s\n" % f[:150])
        return tag, got == want, "".join(out), False
    finally:
        # Delete the copy as soon as it has been used. This harness used to leave every copy behind,
        # and at ~340 MB each x 82 controls that is ~13 GB per gate run - it filled the disk to 0
        # bytes free and then died inside shutil.copytree with a bare "No space left on device",
        # which reads like a broken control rather than a full disk. Cleaning per iteration keeps
        # the peak at ONE copy instead of the whole run.
        shutil.rmtree(str(d), ignore_errors=True)


SHIM_FIXED = ('        try:\n            return int(self.opts.get("width", 800))\n'
              "        except (TypeError, ValueError):\n            return 800")
A7_CALL = "            _req_msgs, _orphaned = _repair_unanswered_tool_calls(_req_msgs)"
A8_CALL = ('            result = _spill_tool_output(getattr(self, "settings", None) or {}, '
           "name, result)")

CONTROLS = [
    ("baseline", None, "test_persistence.py", "green",
     "the suite passes before anything is broken"),
    ("c1_clobber", ("web_shim.py", SHIM_FIXED, "        return 800",
                    "FrameShim.winfo_width() -> hardcoded 800 (the 2026-11-09 bug)"),
     "test_persistence.py", "red", "close must not rewrite the dragged width"),
    ("c2_shim", ("web_shim.py", SHIM_FIXED, "        return 800",
                 "FrameShim.winfo_width() -> hardcoded 800"),
     "test_shims_honest.py", "red", "a constant accessor feeding a saved setting"),
    ("c3_a7", ("deskpilot.py", A7_CALL, "            _orphaned = 0  # CONTROL",
               "A7 repair call removed from the request path"),
     "test_agent_hardening.py", "red", "wiring asserted, not just presence"),
    ("c4_a8", ("deskpilot.py", A8_CALL,
               "            result = result[:TOOL_OUTPUT_LIMIT]   # CONTROL",
               "A8 spill replaced by the old silent truncation"),
     "test_agent_hardening.py", "red", "the spill behaviour is gone"),
    ("c5_a6", ("deskpilot.py", "                    repeat_seen[_rep_sig] = "
                               "repeat_seen.get(_rep_sig, 0) + 1",
               "                    pass  # CONTROL: detection disabled",
               "A6 repeat detection disabled"),
     "test_agent_hardening.py", "red", "the nudge never fires"),
    ("c6_render", ("web_ui.html", 'max-height:var(--text-max, 220px)',
                   "max-height:220px",
                   "composer CSS cap restored to a fixed 220px"),
     "test_shell_render.py", "red", "the drag is silently capped again"),
    # ── batch 2 (M1' / M2 / M3). Single-line anchors ONLY: deskpilot.py is CRLF, and break_it
    #    matches raw text, so a needle containing \n can never match it. Batch 1's controls are
    #    single-line for the same reason.
    ("c7_m1_stamp", ("deskpilot.py",
                     "                _segs = _ctx_segment_sizes(_sysmsg, enabled_tools, "
                     "_req_msgs, _mcp_names)",
                     "                pass  # CONTROL: snapshot call removed",
                     "M1' stamp call removed from the loop"),
     "test_context_budget.py", "red", "the loop never snapshots, so the Context tab is dead"),
    ("c8_m2_leak", ("deskpilot.py",
                    "        self._ctx_est = int(segs.get(\"total\") or 0)",
                    "        self._ctx_used = int(segs.get(\"total\") or 0)  # CONTROL: leak",
                    "display estimate written into the value that gates compaction"),
     "test_context_budget.py", "red",
     "THE SAFETY PROPERTY: an estimate must never move _ctx_used"),
    ("c9_m3_floor", ("deskpilot.py",
                     "        if _old_chars < COMPACTION_MIN_OLD_CHARS:",
                     "        if _old_chars < 0:",
                     "M3 char floor disabled"),
     "test_context_budget.py", "red",
     "a summary round trip is spent on history with nothing to fold"),
    ("c10_approx", ("deskpilot.py",
                    "        _pre = \"~\" if approximate else \"\"",
                    "        _pre = \"\"  # CONTROL: estimate marker dropped",
                    "the '~' estimate marker removed from fmt_ctx_used"),
     "test_context_budget.py", "red",
     "an unconfirmed number is shown as though the server measured it"),
    # ── batch 3 (the inspector panel)
    ("c11_dir", ("deskpilot.py",
                 "                parent = os.path.dirname(path)",
                 '                parent = ""  # CONTROL: the backslash bug this suite caught',
                 "card directory silently empty for every Windows path"),
     "test_inspector_panel.py", "red",
     "the exact bug the batch-3 suite found in my own code - cards with no folder"),
    ("c12_chrome", ("web_main.py",
                    '        "panel_files": self._panel_files(chat),',
                    '        # CONTROL: panel data dropped from chrome',
                    "chrome no longer carries the file cards"),
     "test_inspector_panel.py", "red",
     "the helper exists but nothing reads it - the recurring failure in this project"),
    # The hook line carries a trailing comment so the anchor is UNIQUE: `  renderPanel();` alone is
    # a substring of the 4-space `    renderPanel();` in the toggle handler, and break_it refuses an
    # ambiguous anchor rather than patching the wrong line.
    ("c13_hook", ("web_ui.html",
                 "  renderPanel();   // every chrome push repaints the inspector (SOW batch 3)",
                 "  // CONTROL: panel never repainted",
                  "renderChrome no longer repaints the panel"),
     "test_inspector_panel.py", "red", "panel renders once at boot and then goes stale"),
    ("c14_setter", ("web_main.py",
                    '            return _persist_setting(self.w, "panel_width", w)',
                    "            return True  # CONTROL: sets memory, never saves",
                    "panel width stops being persisted"),
     "test_inspector_panel.py", "red",
     "SOW 7a: a value saved only in memory is lost on restart - the sidebar bug again"),
    ("c15_state", ("deskpilot.py",
                   '                    state = "modified"',
                   '                    state = "new"  # CONTROL: states collapse',
                   "every file reported with one state"),
     "test_inspector_panel.py", "red",
     "the panel invents states instead of reading them from the manifest"),
    # Only the RENDER suite can see these two: they are layout and geometry, invisible to Python.
    ("c16_direction", ("web_ui.html",
                       "    const w = Math.max(PANEL_MIN, Math.min(PANEL_MAX, "
                       "startW + (startX - e.clientX)));",
                       "    const w = Math.max(PANEL_MIN, Math.min(PANEL_MAX, "
                       "startW + (e.clientX - startX)));",
                       "panel sash drag direction un-mirrored"),
     "test_panel_render.py", "red",
     "a right-hand column that narrows when you drag it wider - only measurable in a browser"),
    ("c17_rebuild", ("web_ui.html",
                     "  if (sig === panelSig) return;      // 20 Hz: rebuild only on a real change",
                     "  // CONTROL: no gate",
                     "the signature gate removed, so every chrome push rebuilds"),
     "test_panel_render.py", "red",
     "a forced reflow 20 times a second (the appliedComposerH bug)"),
    # ── batch 4 (the font fix + the Context tab)
    ("c18_font_ratio", ("transcript_html.py",
                        '                out["font-size"] = "calc(var(--cfs) * %.4f)" '
                        "% (px / base_px)",
                        '                out["font-size"] = "calc(var(--cfs) * %.4f)" '
                        "% (px / _CFS_BASE)  # CONTROL: the owner's bug, back",
                        "ratio normalised by the hardcoded 13 again, so ui_font_size leaks into "
                        "chat text"),
     "test_inspector_panel.py", "red",
     "THE REPORTED DEFECT: chat text renders larger than the composer and chat_font_size only "
     "scales the error"),
    ("c19_base_param", ("transcript_html.py",
                        "            css = _css_from_tag(c, self.base_px)",
                        "            css = _css_from_tag(c, base_px)  # CONTROL: ignores the "
                        "derivation",
                        "the derived base is bypassed for the raw parameter"),
     "test_inspector_panel.py", "red",
     "the exact mistake the first draft made - it turned the fix into a divide-by-zero"),
    ("c20_ctx_chrome", ("web_main.py",
                        '        "ctx_segments": dict(getattr(self, "_ctx_segments", {}) or {}),',
                        "        # CONTROL: segments dropped from chrome",
                        "chrome no longer carries the batch-2 snapshot"),
     "test_inspector_panel.py", "red",
     "the helper exists and is computed every step but nothing displays it"),
    ("c21_ctx_branch", ("web_ui.html",
                        '  if (tab === "context") { body.innerHTML = renderContext(); return; }',
                        "  // CONTROL: context branch removed",
                        "the Context tab falls through to the Files renderer"),
     "test_panel_render.py", "red", "clicking Context shows the wrong content"),
    ("c22_badge", ("web_ui.html",
                   '  setCount("cPlan", (Number(S.plan_chars) || 0) && !(S.todos || []).length ? 1 : 0);',
                   '  setCount("cPlan", (S.todos || []).length);  // CONTROL: counts everything',
                   "the Plan number counts steps instead of a plan that waits for you"),
     "test_panel_render.py", "red",
     "a number on a tab must mean running or needs you"),
    # ── batch 5 (B1 Always allow · B2 denial wording · A9 ask_user_question)
    # Single-line replacements only, and each must leave the file COMPILING. deskpilot.py is CRLF so
    # break_it can never match a needle containing \n; deleting one line of a three-line statement
    # would leave a syntax error, and the control would go red for the wrong reason - a crash proves
    # nothing about the specific check. So each control rewrites a line into valid code that has the
    # bug, rather than removing code.
    ("c25_always_btn", ("deskpilot.py",
                        '            tk.Button(row, text="Always allow", '
                        'command=lambda: answer("always"),',
                        '            tk.Button(row, text="Allow", '
                        'command=lambda: answer("always"),',
                        "the third option is no longer offered as such"),
     "test_permissions_batch5.py", "red",
     "the owner asked for a third option mid-turn; without it they must hunt for the chip"),
    ("c26_no_persist", ("deskpilot.py",
                        "                self._post(lambda n=name: "
                        "self._grant_permission_always(n))",
                        "                pass  # CONTROL: grant recorded but never persisted",
                        "'Always allow' stops changing the setting"),
     "test_permissions_batch5.py", "red",
     "the button would grant once and lie: the chip stays 'ask' and you are asked again"),
    ("c27_bool_leak", ("web_main.py",
                       '        return choice in ("always", "allow", "yes", "true")',
                       '        return bool(choice)  # CONTROL: truthiness instead of a whitelist',
                       "any non-empty answer grants, including 'deny'"),
     "test_permissions_batch5.py", "red",
     "clicking Deny would RUN the tool - the pinned refusal contract, inverted"),
    # NOTE: no control for B2's wording. _denial_text's return spans four lines, and a single-line
    # replacement of the first would leave the other three dangling (syntax error) - a control that
    # crashes rather than detects. The suite pins the wording directly instead (12 checks) plus
    # "no live return still emits the old bare refusal", which is the stronger assertion anyway.
    ("c29_ask_perm", ("deskpilot.py",
                      '    "ask_user_question":       "always",',
                      '    "ask_user_question":       "ask",',
                      "the asking tool now requires asking permission"),
     "test_permissions_batch5.py", "red",
     "a permission dialog stacked on top of the question it is asking permission to pose"),
    ("c30_question_kind", ("web_ui.html", '  else if (p.kind === "question") {',
                           '  else if (p.kind === "questionX") {',
                           "the kind never matches, so a question renders as generic Yes/No"),
     "test_permissions_batch5.py", "red", "options never appear as buttons"),
    ("c31_none_opt", ("deskpilot.py", "                if o is None:",
                      "                if False:",
                      "a null in options becomes the literal option 'None'"),
     "test_permissions_batch5.py", "red",
     "the real bug this suite caught in my own handler"),
    # The real cause of the owner's "looks very basic" complaint: --muted was referenced 8 times and
    # defined nowhere, so every var(--muted) silently fell back to the inherited --text and the whole
    # panel rendered in one brightness. Reintroducing ONE such reference must turn the suite red.
    ("c23_muted", ("web_ui.html",
                   ".p-empty,.p-note{color:var(--dim); font-size:calc(var(--fs) * 11.5 / 13);",
                   ".p-empty,.p-note{color:var(--muted); font-size:calc(var(--fs) * 11.5 / 13);",
                   "an undefined --muted token referenced again"),
     "test_panel_render.py", "red",
     "an undefined custom property is invisible to computed styles - it quietly inherits --text"),
    ("c24_flat_tabs", ("web_ui.html",
                       "  border:1px solid transparent; background:transparent; color:var(--dim);",
                       "  border:1px solid transparent; background:transparent; color:var(--text);",
                       "inactive tabs given the same brightness as the active one"),
     "test_panel_render.py", "red",
     "the tab bar loses its hierarchy and reads flat - the exact complaint"),
    # ── batch 6 / C7 selection quotes. transcript_html.py and web_ui.html are both LF, so
    #    single-line anchors are safe here too (deskpilot.py is CRLF and needs one-line needles).
    ("c32_no_data_quote", ("transcript_html.py", "        if tag in _QUOTABLE:",
                           "        if False:",
                           "the renderer stops marking quotable blocks"),
     "test_quote_c7.py", "red",
     "without data-quote the popover can never open - the whole feature is dead"),
    ("c33_body_quotable", ("transcript_html.py",
                           '_QUOTABLE = frozenset({"asst_body",',
                           '_QUOTABLE = frozenset({"body", "asst_body",',
                           "the user's own text becomes quotable"),
     "test_quote_c7.py", "red",
     "quoting your own message back at the model looks like it works and is pure noise"),
    ("c34_no_blockquote", ("web_ui.html",
                           'q.split("\\n").map(l => (l.trim() ? "> " + l : ">"))',
                           'q.split("\\n").map(l => l)',
                           "a quote loses its blockquote prefix"),
     "test_quote_c7.py", "red",
     "the quote becomes indistinguishable from text the user typed - the wire format IS the feature"),
    # ── batch 6 / C10 edit + resend. deskpilot.py is CRLF, so every needle below is one line.
    ("c35_nudges_editable", ("deskpilot.py",
                             "        return t not in (str(DANGLING_INTENT_NUDGE).strip(), "
                             "str(MARKER_NUDGE).strip())",
                             "        return True",
                             "the predicate accepts the app's own steering nudges"),
     "test_edit_resend_c10.py", "red",
     "THE C10 trap: a rewind lands on a nudge and silently deletes the user's real message "
     "underneath it while reporting success"),
    ("c36_no_revalidation", ("deskpilot.py",
                             "        if self._resendable_user_index(chat) != replace_index:",
                             "        if False:",
                             "the staged index is trusted instead of re-checked"),
     "test_edit_resend_c10.py", "red",
     "a steering message arriving after the editor opened changes what 'last' means, so the "
     "rewind would truncate a different message than the one shown"),
    ("c37_no_compaction_guard", ("deskpilot.py",
                                 "            if t.startswith(COMPACTION_MARKER) or "
                                 "t.startswith(SESSION_HANDOFF_MARKER):",
                                 "            if False:",
                                 "the compaction refusal removed"),
     "test_edit_resend_c10.py", "red",
     "the rewind would delete messages the surviving summary still claims exist"),
    ("c38_no_repaint", ("deskpilot.py",
                        "            self.load_chat(self.current_chat_id, force=True)",
                        "            pass",
                        "the rewind does not repaint the transcript"),
     "test_edit_resend_c10.py", "red",
     "the pane keeps showing a discarded reply the stored chat no longer contains"),
    ("c39_no_finally", ("web_main.py",
                        "                self.w._replace_index = None",
                        "                pass",
                        "Api.send stops clearing the staged rewind"),
     "test_edit_resend_c10.py", "red",
     "send_message() has five early returns before the hook, so a bailed-out send leaves the "
     "flag armed and the NEXT ordinary send rewinds the chat"),
    # ── batch 6 / C14 the Shell tab as a command log.
    ("c40_no_pairing", ("deskpilot.py",
                        '        name, args = announced.get(tid, ("", ""))',
                        '        name, args = ("", "")',
                        "the log stops pairing a result with the call that asked for it"),
     "test_shell_tab_c14.py", "red",
     "THE C14 premise: a tool row stores only the RESULT, so without the pairing the tab shows "
     "nameless rows with no command - the one thing the pane exists to show"),
    ("c41_oldest_first", ("deskpilot.py", "        rows.reverse()", "        pass",
                          "the log is not reversed"),
     "test_shell_tab_c14.py", "red",
     "the newest command ends up at the bottom, and with the cap applied first the log would show "
     "only the OLDEST sixty calls"),
    ("c42_no_cap", ("deskpilot.py", "        return rows[:self.SHELL_ROWS_MAX]",
                    "        return rows", "the row cap removed"),
     "test_shell_tab_c14.py", "red",
     "chrome is rebuilt whenever it is dirty including mid-stream, so an unbounded log grows with "
     "the conversation"),
    ("c43_error_blind", ("deskpilot.py",
                         '            "state": "error" if content.lstrip().startswith("ERROR:") '
                         'else "ok",',
                         '            "state": "ok",',
                         "failed calls are reported as successes"),
     "test_shell_tab_c14.py", "red",
     "a log that cannot show which command failed is decoration - the app's own convention is that "
     "28 tool sites return an ERROR: prefix"),
    ("c44_no_chrome_key", ("web_main.py",
                           '        "panel_shell": self._panel_shell(chat),',
                           "        # (removed)",
                           "chrome stops carrying the log"),
     "test_shell_tab_c14.py", "red",
     "the tab renders its empty state forever with the data sitting one method away"),
    # ── batch 6 / S3 the AGENTS.md compatibility read.
    ("c45_pure_mode_leaks", ("deskpilot.py", '    if studio != "pure":', "    if True:",
                             "Studio 'pure' stops suppressing the injected context"),
     "test_agents_md_s3.py", "red",
     "'pure' means 'answer from the model alone'; leaking the project file and the repo rules into "
     "it breaks the mode's whole contract - and this is the same guard that keeps the ⇌ preview "
     "honest after the drift this change fixed"),
    ("c46_repo_block_dropped", ("deskpilot.py",
                                "        for blk in (_active_project_block(project), "
                                "_agents_md_block(workspace)):",
                                "        for blk in (_active_project_block(project),):",
                                "the repo instructions stop being assembled"),
     "test_agents_md_s3.py", "red",
     "the feature is the read; without it an existing AGENTS.md is silently ignored"),
    ("c47_filename_literal", ("deskpilot.py",
                              "        p = Path(ws) / AGENTS_MD_NAME",
                              '        p = Path(ws) / "AGENTS.markdown"',
                              "the reader stops using the filename constant"),
     "test_agents_md_s3.py", "red",
     "the constant becomes a lie and the real convention (AGENTS.md) is never found"),
    ("c48_blank_file_injects", ("deskpilot.py", "    if not body.strip():", "    if False:",
                                "an empty AGENTS.md still produces a block"),
     "test_agents_md_s3.py", "red",
     "a placeholder file would inject an empty header into every request in that repo"),
    # ── batch 6 / the owner's 2026-11-10 UI pass: chat bubbles, terminal Shell, exit codes.
    ("c49_no_turn_wrappers", ("transcript_html.py",
                              '            parts.append(\'<div class="turn %s">%s</div>\''
                              ' % (role, "\\n".join(group)))',
                              '            parts.append("\\n".join(group))',
                              "the renderer stops emitting .turn containers"),
     "test_chat_bubbles.py", "red",
     "bubbles are the whole feature - without the container every line is its own unaligned block "
     "and the user's turns are no longer distinguishable from the model's"),
    ("c50_roles_never_split", ("transcript_html.py", "            if r != role:", "            if False:",
                               "consecutive blocks never split on a role change"),
     "test_chat_bubbles.py", "red",
     "the entire transcript collapses into ONE group, so a reply gets swallowed into the user's "
     "bubble above it - the failure a role test that only checks one direction would miss"),
    ("c51_blank_inside_bubble", ("transcript_html.py",
                                 "            if html == '<div class=\"blank\"></div>':",
                                 "            if False:",
                                 "blank lines stop being held outside the groups"),
     "test_chat_bubbles.py", "red",
     "a spacer between a turn and the reply would sit INSIDE the bubble, opening and closing it and "
     "showing a gap in the middle of the user's message"),
    ("c52_exit_zero_for_all", ("deskpilot.py",
                               '        if name == "run_shell" and not (content or "").lstrip()'
                               '.startswith("ERROR:"):',
                               "        if True:",
                               "every tool result is inferred to have exited 0"),
     "test_shell_tab_c14.py", "red",
     "the fabrication this rule exists to prevent: a pill reading 'Exit 0' on a tool that never "
     "reported any exit status is a made-up fact in the UI"),
    ("c53_durations_dropped", ("deskpilot.py",
                               '                         "dur": (m.get("dur") if isinstance('
                               'm.get("dur"), (int, float))',
                               '                         "dur": (None if isinstance(0, (int, float))',
                               "the log stops carrying measured durations"),
     "test_shell_tab_c14.py", "red",
     "the 'Ran 27s' the owner asked for silently disappears while the cards still render"),
    # The owner's 2026-11-10 complaint: clicking a command put its output at the BOTTOM of the whole
    # list instead of under that command. This is the exact old shape - detail appended after every
    # card - so the placement checks must go red when it comes back.
    ("c54_detail_at_list_end", ("web_ui.html",
                                '      + (sel ? detail : "");',
                                '      + "";',
                                "the output stops being inserted under its own card"),
     "test_shell_tab_c14.py", "red",
     "THE REPORTED DEFECT: the answer for the first command renders below the LAST card, so the user "
     "has to hunt for which command a block of output belongs to"),
    # ── v1.2.60 / the owner's colour-coding pass: shell orange, tool call blue, inline code cyan.
    ("c55_inline_code_class_dropped", ("transcript_html.py",
                                       's = \'<%s class="%s">%s</%s>\' % (el, t, s, el)',
                                       's = "<%s>%s</%s>" % (el, s, el)',
                                       "inline spans go back to a bare <code> with no class"),
     "test_colour_coding.py", "red",
     "the one chat-box colour that was genuinely missing: .inline_code{color:#7DD3FC} matches nothing "
     "on a bare <code>, so every inline code span renders body-coloured"),
    ("c56_all_calls_one_colour", ("deskpilot.py",
                                  'return COL["warning"] if self._tool_kind(name) == "shell" '
                                  'else COL["accent"]',
                                  'return COL["accent"]',
                                  "shell calls lose their distinct hue"),
     "test_colour_coding.py", "red",
     "the owner's 'shell is in orange, tool call is in blue': with one colour for both, a command and "
     "a file read are indistinguishable at a glance"),
    ("c57_shell_kind_dropped", ("deskpilot.py", '"kind": self._tool_kind(name),',
                                '"kind": "tool",',
                                "the Shell tab stops classifying commands"),
     "test_colour_coding.py", "red",
     "the panel would read every call as a generic tool, so a shell command goes blue there while "
     "staying orange in the transcript - the two views disagreeing about the same call"),
    ("c58_no_generated_stylesheet", ("_browser.py", '"__CSS__": json.dumps(merged.get("css") or "")',
                                     '"__CSS__": json.dumps("")',
                                     "the harness stops shipping the renderer's stylesheet"),
     "test_colour_coding.py", "red",
     "THE VACUITY CONTROL: with css empty, every tag-table colour computes to inherited body text, so "
     "a colour suite can only measure the wrong thing - this is the bug that made earlier browser "
     "tests unable to see colour coding at all"),
    # The owner's 2026-11-10 report: "colors are still not working in the main chat window". The style
    # table was a boot snapshot, so tags minted per drawer were invisible to the span emitter and every
    # tool call / output / reasoning header rendered white. Self-assignment keeps the line valid while
    # restoring exactly the broken behaviour (styles stay as built at construction).
    ("c59_styles_frozen_at_boot", ("transcript_html.py",
                                   "            self._refresh_styles(self._live)",
                                   "            self._styles = dict(self._styles)",
                                   "the style table stops following the live tag table"),
     "test_colour_coding.py", "red",
     "THE REPORTED DEFECT, and the one this suite missed while reporting 32 passes: the app builds ONE "
     "renderer at startup and mints drawer tags during a turn, so a boot-snapshot table colours "
     "nothing that exists - white headers in the chat window while the inspector stayed coloured"),
    # The vacuity guard for the FIXTURE. The first attempt forced the reported boolean to True, which
    # proved nothing - a reported value is not the condition, so the suite stayed green (the harness
    # caught its own control doing this). This instead rebuilds the renderer after the drawers exist,
    # which is the actual mistake every earlier probe made: the boot snapshot then already contains the
    # drawer tags, and a frozen style table is indistinguishable from a live one.
    ("c60_renderer_built_after_minting", ("test_colour_coding.py",
                                          "TRANSCRIPT = R.render(buf)",
                                          "R = HtmlRenderer(buf.tag_map())\nTRANSCRIPT = R.render(buf)",
                                          "the fixture builds its renderer after the drawers exist"),
     "test_colour_coding.py", "red",
     "if the renderer is constructed after minting, its snapshot already knows every drawer tag, so "
     "the suite can no longer tell a live-refreshing style table from a frozen one and passes on "
     "broken product code - the exact blind spot that let c59 through on 2026-11-10"),
    # ── v1.2.63 / MCP tools folded under one header per server (owner: "can't have it cluttering up
    # the UI"). Sections 1-6 of test_tool_chips.py run with no MCP server connected, so the whole MCP
    # branch was previously exercised by nothing at all.
    ("c61_header_never_collapses", ("web_main.py", "            open_ = server in expanded",
                                    "            open_ = True",
                                    "the fold state is ignored and every server shows all its tools"),
     "test_tool_chips.py", "red",
     "THE REPORTED CLUTTER: a connected 25-tool Playwright server paints 25 chips across four rows "
     "before the owner has asked to see any of them"),
    ("c62_header_routes_to_cycle_perm", ("web_ui.html",
                                         # v1.2.145: the arrow now branches built-in vs MCP;
                                         # the MCP branch is the one this control breaks
                                         '        else call("toggle_mcp_group", t.server);',
                                         '        else call("cycle_perm", t.name);  /* CONTROL */',
                                         "the server header's arrow is routed through the permission "
                                         "cycle"),
     "test_tool_chips.py", "red",
     "the hazard of a header that looks like a chip: it would write a bogus 'mcp_group:Playrght' "
     "permission key and silently change what the model may call"),
    ("c63_strip_cap_removed", ("web_ui.html",
                               "  max-height:calc(var(--fs) * 5.5); overflow-y:auto;",
                               "  max-height:none; overflow-y:visible;",
                               "the strip grows instead of scrolling"),
     "test_tool_chips.py", "red",
     "the affordance that removes the clutter re-creating it: expanding a big server measured 9 rows "
     "/ 146px in the composer column, eating the chat above it"),
    ("c64_mixed_header_claims_one_state", ("web_main.py",
                                           '                "state": (next(iter(states)) if '
                                           'unanimous else "mixed"),',
                                           '                "state": (next(iter(states))),',
                                           "a header reports its first tool's state regardless of the "
                                           "rest"),
     "test_tool_chips.py", "red",
     "a green 'always' header over a server whose tools mostly still ask is a fabricated fact about "
     "permissions, in the one place the owner looks to see them"),
    # ── v1.2.64 / the owner's 2026-11-11 report: chips all blue, clicking appeared to do nothing.
    # THE BUG WAS ONE CSS LINE. `.tb-chip.mcp{color:var(--accent)}` sat after .allow/.ask/.off at the
    # SAME specificity, so it won the cascade. Classes were right, state was right, the click handler
    # was right - only the rendered colour lied, and colour IS the feedback. No source-grep check can
    # see that, which is why c65 is the first control proven by a COMPUTED-COLOUR assertion.
    ("c65_mcp_blue_rule_reinstated", ("web_ui.html",
                                      ".tb-chip.grp:hover{border-color:var(--accent)}",
                                      ".tb-chip.grp:hover{border-color:var(--accent)}\n"
                                      ".tb-chip.mcp{color:var(--accent)}",
                                      "the blue MCP rule comes back, after the state rules"),
     "test_tool_chips.py", "red",
     "THE REPORTED DEFECT: every MCP chip computes the same blue whatever its permission, so a "
     "working control looks dead. Inserted after .allow/.ask/.off so it wins the cascade exactly as "
     "the original did"),
    ("c66_header_has_one_control", ("web_ui.html", 'nm.className = "gnm";', 'nm.className = "gnm x";',
                                    "the name span loses the class the page and tests key on"),
     "test_tool_chips.py", "red",
     "the header's two halves are addressed by class; if the name span is unidentifiable the bulk-set "
     "control is unreachable and shift-click undo with it"),
    ("c67_bulk_change_not_snapshotted", ("web_main.py",
                                         '            prev[server] = {n: tp.get(n, '
                                         'app.DEFAULT_PERMS.get(n, "ask")) for n in names}',
                                         '            prev[server] = {}',
                                         "the bulk change stops saving the previous mix"),
     "test_tool_chips.py", "red",
     "'set all 25 to allow' would destroy a mix the owner tuned tool by tool with no way back - the "
     "reason the existing 'Tools off' feature snapshots before it writes"),
    # ── v1.2.65 / the legend "blends in ... looks like an additional tool" (owner 2026-11-11).
    # ⚠ This control exists because the FIRST version of the check that catches it was vacuous: it read
    # getComputedStyle, and an element with `display:contents` still reports its specified border and
    # background while painting no box at all. The check passed on the exact bug. The assertion now
    # measures the rendered box (getBoundingClientRect), which is what this control breaks.
    ("c68_legend_back_to_contents", ("web_ui.html",
                                     "  display:inline-flex; align-items:center; gap:8px; "
                                     "flex:0 0 auto;",
                                     "  display:contents; align-items:center; gap:8px; flex:0 0 auto;",
                                     "the legend stops painting a box"),
     "test_tool_chips.py", "red",
     "THE REPORTED DEFECT: with no box the legend's parts are bare flex items at the chips' baseline, "
     "so the key to the strip reads as one more tool - and a computed-style-only check cannot see it"),
    # ── v1.2.66 / "the allow ask and off are too faint, very hard to see/read" (owner 2026-11-11).
    # A regression I introduced MYSELF the previous turn: while quieting the legend as a unit I set its
    # key words to --faint, which measures 2.72:1 against the pill - under WCAG AA's 4.5. Restyling for
    # SHAPE said nothing about whether the words could still be READ.
    ("c69_legend_keys_faint", ("web_ui.html",
                               "        font-size:calc(var(--fs) * 10.5 / 13); font-weight:600; "
                               "color:var(--dim);",
                               "        font-size:calc(var(--fs) * 10.5 / 13); font-weight:600; "
                               "color:var(--faint);",
                               "the key words drop to the faintest token in the palette"),
     "test_tool_chips.py", "red",
     "THE REPORTED DEFECT, restated as a number: --faint on the pill is 2.72:1, below the 4.5 the "
     "check enforces, so the words that EXPLAIN the colour code cannot be read"),
    # ── C12 per-chat sidebar state (v1.2.67). Two of these break a feature; the first breaks a lie.
    ("c70_running_ignores_busy", ("web_main.py",
                                  '"running": bool(busy and cid == running),',
                                  '"running": cid == running,',
                                  "the pre-C12 projection: the id alone, with no turn flag"),
     "test_chat_states_c12.py", "red",
     "THE PRE-EXISTING BUG, not a feature check: _run_chat_id is never reset, so the green pulse "
     "stayed lit on the last-run chat for the rest of the session. A sidebar that reports activity "
     "that ended an hour ago is worse than no sidebar"),
    ("c71_pending_flag_dropped", ("web_main.py",
                                  '"pending": bool(awaiting and cid == running),',
                                  '"pending": False,',
                                  "the row stops carrying the awaiting signal"),
     "test_chat_states_c12.py", "red",
     "a parked worker with no visible state is the whole reason C12 Pending exists"),
    ("c72_no_repaint_hook", ("web_main.py",
                             "    def _on_chat_state_change(self) -> None:",
                             "    def _on_chat_state_change_DISABLED(self) -> None:",
                             "the web override is renamed away, so the base no-op runs"),
     "test_chat_states_c12.py", "red",
     "the flag changes but nothing marks chrome dirty, so 'waiting for you' reaches the page on the "
     "next unrelated repaint - or never, because a parked worker changes nothing else"),
    ("c73_permission_wait_unwrapped", ("deskpilot.py",
                                       'self._await_user_begin()      # C12: the sidebar says "waiting for you" while this blocks',
                                       "pass  # CONTROL",
                                       "the permission modal stops announcing that it is parked"),
     "test_chat_states_c12.py", "red",
     "wiring, not presence: the counter and the projection can both be perfect while no code ever "
     "increments the counter"),
    ("c74_finished_never_acked", ("deskpilot.py",
                                  "        if self._turn_done_unseen == cid:",
                                  "        if False:",
                                  "opening a chat stops clearing its marker"),
     "test_chat_states_c12.py", "red",
     "a badge that never clears becomes wallpaper, and the user learns to ignore the whole column"),
    ("c75_chip_text_matches_bg", ("web_ui.html",
                                  ".cstate.pend{background:var(--warning)}",
                                  ".cstate.pend{background:var(--warning); color:var(--warning)}",
                                  "the word is painted in its own background colour"),
     "test_chat_states_c12.py", "red",
     "1.00:1 - invisible. The contrast check reads the chip's OWN painted background, so it cannot be "
     "satisfied by a colour that happens to be legible against the row"),
    ("c76_chip_text_faint", ("web_ui.html",
                             "  padding:1px 5px; border-radius:4px; color:var(--surface);",
                             "  padding:1px 5px; border-radius:4px; color:var(--faint);",
                             "chip text drops to the faintest token"),
     "test_chat_states_c12.py", "red",
     "2.29:1 dark / 1.91:1 light against amber - the same mistake the legend made one version ago, "
     "caught here before it ships"),
    # ── THE control that matters most here. c73 patches the TK permission modal and goes red while the
    # web build stays completely dead, because web_main.py OVERRIDES all three dialogs. That is not
    # hypothetical: it is exactly what happened while writing this feature - the first version wrapped
    # only the Tk copies, every control passed, and the dot could never have lit in the shipped app.
    ("c77_web_override_unwrapped", ("web_main.py",
                                    "        self._await_user_begin()      # C12: THIS is the "
                                    "override the web build actually calls",
                                    "        pass  # CONTROL",
                                    "the WEB permission dialog stops announcing it is parked, while "
                                    "the Tk copy still does"),
     "test_chat_states_c12.py", "red",
     "the shipped build is the web one: a feature wired only into the code path that never runs is "
     "not a feature. Caught behaviourally (a stub dialog reads the counter at the instant it is "
     "shown), because a source grep for '_await_user_begin' passes on the dead Tk copy"),
    # ── C11 model-generated titles (v1.2.67). These four pin the COST and SAFETY guarantees, which
    # is where a title feature actually breaks in production - not whether a title appears.
    ("c78_title_asks_every_turn", ("deskpilot.py",
                                   "               if self._is_editable_user_msg(m)) > 1:",
                                   "               if False:",
                                   "the first-turn bound is removed"),
     "test_chat_titles_c11.py", "red",
     "the expensive one: the remaining guard stays true forever whenever a server refuses titles, so "
     "EVERY turn fires a doomed extra request against an engine measured as single-slot. A feature "
     "that works is worth less than one that cannot cost the user their turn"),
    ("c79_title_drops_tools", ("deskpilot.py",
                               '                kwargs["tools"] = tools',
                               "                pass  # CONTROL",
                               "the title request omits the turn's tools array"),
     "test_chat_titles_c11.py", "red",
     "the tools block is part of the cached prefix, so leaving it out makes the title request a "
     "DIFFERENT prompt - the exact prefix-bust this project spent a long investigation measuring "
     "(history/kv-cache-reread.md)"),
    ("c80_title_leaves_thinking_on", ("deskpilot.py",
                                      '        attempts = [{"enable_thinking": False}, None]',
                                      "        attempts = [None]",
                                      "thinking is no longer suppressed for a title"),
     "test_chat_titles_c11.py", "red",
     "reasoning tokens are charged against max_tokens, so a reasoning model given 512 can spend all "
     "of them thinking and return an empty title every time (the recorded DeepSeek trap)"),
    ("c81_renamed_chat_retitled", ("deskpilot.py",
                                   '        if not chat or chat.get("title") != '
                                   'chat.get("_auto_title"):',
                                   "        if not chat:",
                                   "the 'the human named this' guard is gone"),
     "test_chat_titles_c11.py", "red",
     "a generated title would overwrite a name the user chose - the one thing that must never happen "
     "to someone's own filing"),
    # ── the pump recursion, found while chasing this feature and PRE-EXISTING (v1.2.67).
    # In the web build root.after() hands its callback to _ui_queue, so the pump's own reschedule
    # re-entered _poll_ui_queue and added a stack frame every 50 ms until RecursionError fired inside
    # queue.get_nowait(). Recorded 2026-11-10 as "unreproducible"; it is timing-dependent, and the
    # A/B that pinned it is in history/testing-conventions-and-gotchas.md.
    # SINGLE-LINE anchor on purpose: deskpilot.py is CRLF, and a multi-line anchor here reported
    # "could not apply the control" - the harness counts occurrences in text where the line endings
    # do not match the \n in the pattern. Every other control on this file is single-line for the
    # same reason. `if False:` keeps the return statement in place and only disables the test.
    ("c82_pump_reentrancy_guard_off", ("deskpilot.py",
                                       "        if self._polling:",
                                       "        if False:",
                                       "the re-entrancy guard is disabled"),
     "test_web_shell.py", "red",
     "the pump calls itself through the queue in the web build, so the stack grows one frame per "
     "50 ms and dies in RecursionError - the defect behind the long-standing 'printed a Traceback "
     "but exited 0' gate report"),
    # ── C15 image zoom (v1.2.68). The first of these restores THE REPORTED DEFECT, and it is the
    # reason the suite's load-bearing check is a window.open SPY rather than 'did something happen':
    # headless Chromium really does open a tab, so a naive test passes on the broken build.
    ("c83_thumb_opens_a_window", ("web_ui.html",
                                  '    img.onclick = () => showLightbox(img.src, img.alt, '
                                  'img.dataset.full || "");',
                                  '    img.onclick = () => window.open(img.src, "_blank");',
                                  "the thumbnail click goes back to opening a browser tab"),
     "test_image_zoom_c15.py", "red",
     "THE REPORTED DEFECT: a pywebview window has no tab target, so the click is silently swallowed "
     "while cursor:zoom-in keeps promising a zoom. Caught by the spy, because the browser itself "
     "cannot tell these two builds apart. NOTE: this anchor had to be UPDATED when the handler grew a "
     "third argument - a control whose anchor no longer matches stops testing anything while still "
     "reporting itself as applied, so re-check anchors after editing the line they patch"),
    ("c84_image_click_closes", ("web_ui.html",
                                '$("lightbox").onclick = (e) => { if (e.target !== $("lb-img")) '
                                'hideLightbox(); };',
                                '$("lightbox").onclick = () => hideLightbox();',
                                "any click closes the overlay, including on the image itself"),
     "test_image_zoom_c15.py", "red",
     "you click the image to READ it; a click on it flinging the view shut is the bug every bad "
     "lightbox ships with"),
    ("c85_esc_guarded_away", ("web_ui.html",
                              '  if ($("lightbox").classList.contains("hidden")) return;',
                              "  if (false) return;",
                              "the closed lightbox no longer bails out of the Escape handler"),
     "test_image_zoom_c15.py", "red",
     "with stopPropagation next door, a closed overlay would still eat every Escape in the app - "
     "killing the quote popover and the permission modal's dismissal"),
    ("c86_src_held_after_close", ("web_ui.html",
                                  '  $("lb-img").removeAttribute("src");',
                                  "  void 0;",
                                  "closing keeps the full-size image decoded"),
     "test_image_zoom_c15.py", "red",
     "a full screenshot decodes to many megabytes of bitmap; holding it after close leaks it for the "
     "rest of the session"),
    # ── C15 round 2 (v1.2.69): the overlay opened but showed the SAME size, because the embedded
    # image is a 400px thumbnail. These pin the fetch-the-original half, which is the actual fix.
    ("c87_no_full_fetch", ("web_ui.html",
                           '  call("image_full", full).then((r) => {',
                           '  Promise.resolve({}).then((r) => {',
                           "the lightbox never asks the app for the original"),
    # The replacement must stay VALID JavaScript. An earlier draft wrote `if (false) (r) => {`, which
    # is a parse error: the whole page script dies, every check goes red, and the control "behaves"
    # while proving nothing about the line it patched. A control that breaks the build is not a
    # control - it is a syntax error with a name.
     "test_image_zoom_c15.py", "red",
     "THE ROUND-2 REPORTED DEFECT: enlarging the element recovers pixels that were never in the "
     "bytes, so the owner saw the chat size again. This is the one line that makes it bigger"),
    ("c88_data_full_never_emitted", ("transcript_html.py",
                                     '            full = html.escape(str((getattr(rec, "props", {}) '
                                     'or {}).get("path", "") or ""),',
                                     '            full = "",',
                                     "the renderer stops carrying the original's path to the page"),
     "test_image_zoom_c15.py", "red",
     "without data-full the page cannot ask, and the failure is invisible: the overlay still opens, "
     "still shows the thumbnail, and looks exactly like round 1"),
    ("c89_full_uri_reads_any_path", ("deskpilot.py",
                                     "        if not want or want not in {p for _r, _i, p in "
                                     "self._image_thumbs if p}:",
                                     "        if False:",
                                     "the allow-list is removed from the bridge resolver"),
     "test_image_zoom_c15.py", "red",
     "this is a page-callable method taking an arbitrary string: without the allow-list it is an "
     "arbitrary-file-read primitive that base64s any path into the page, not an image zoom"),
    ("c90_says_nothing_when_no_original", ("web_ui.html",
                                           '  if (!full) {',
                                           "  if (full) {",
                                           "the no-original branch is inverted, so it asks anyway"),
     "test_image_zoom_c15.py", "red",
     "the honest case (inline data: URL, or the file was deleted) must SAY 'no larger copy "
     "available' instead of silently re-showing the same pixels - which is the exact complaint that "
     "started round 2"),
    # ── C15 round 3 (v1.2.70): the owner's image was an INLINE attachment with no file path, so the
    # file-based half could never help it. These pin the token path AND the override-signature trap.
    ("c91_web_override_drops_full_uri", ("web_main.py",
                                         "                         full_uri: Optional[str] = None) "
                                         "-> bool:",
                                         "                         full_uri_x: Optional[str] = None) "
                                         "-> bool:",
                                         "the web override renames the parameter the base class "
                                         "passes by keyword"),
     "test_image_zoom_c15.py", "red",
     "THE REGRESSION I NEARLY SHIPPED: the base class calls _embed_pil_image(img, full_uri=url), the "
     "web build OVERRIDES that method, and an override missing the kwarg raises TypeError - which the "
     "caller's except swallows into the 'Image attached' text line, so images would silently stop "
     "rendering. Renamed rather than deleted so the replacement stays valid Python: a signature that "
     "fails to parse kills the whole page and the control goes red for the wrong reason"),
    ("c92_token_branch_removed", ("deskpilot.py",
                                  "            if want.startswith(FULL_IMAGE_TOKEN_PREFIX):",
                                  "            if False:",
                                  "the resolver stops recognising inline-attachment tokens"),
     "test_image_zoom_c15.py", "red",
     "the token then falls through to the path allow-list, misses, and returns None - so an inline "
     "attachment is back to showing the 400px embed, which is the exact 'nope' the owner reported"),
    ("c93_full_cache_unbounded", ("deskpilot.py",
                                  "        while len(self._image_full) > FULL_IMAGE_CACHE_MAX:",
                                  "        while False:",
                                  "the token cache is never evicted"),
     "test_image_zoom_c15.py", "red",
     "each entry holds a full-resolution data URI (hundreds of KB); unbounded, a long session with "
     "many screenshots keeps every original alive for the life of the process"),
    # ── v1.2.71 composer air (owner 2026-11-11 ~05:28: "one line but still rather large, a lot of "
    # empty space above and below the typed line"). Each replacement stays valid CSS/JS on purpose.
    ("c94_line_height_back_to_1_5", ("web_ui.html",
                                     "  line-height:1.25;",
                                     "  line-height:1.5;",
                                     "the line box grows back to 1.5x the font"),
     "test_shell_render.py", "red",
     "half-leading is the invisible half of the complaint: at cfs 16 it put 4px above AND below the "
     "glyph, which no padding change would have removed"),
    ("c95_floor_back_to_34", ("web_ui.html",
                              "  min-height:calc(var(--cfs) * 1.25 + 5px);",
                              "  min-height:calc(var(--cfs) * 1.5 + 10px);",
                              "the one-line floor returns to 34px at cfs 16"),
     "test_shell_render.py", "red",
     "the box itself; note the floor and the padding are one formula, so a test that only checks "
     "padding would pass with the box still 9px too tall"),
    ("c96_stale_pin_freezes_box", ("web_ui.html",
                                   "  return h === legacyFloor ? 0 : h;",
                                   "  return h;",
                                   "a stored legacy-floor value pins the box again"),
     "test_shell_render.py", "red",
     "THE OWNER'S LITERAL PROFILE: stored 34 at cfs 16. 34 is ABOVE the new 25px floor, so ignoring "
     "pins <= floor did nothing for them - it was the OLD floor (16*1.5+10), written by a stray click. "
     "A control expecting GREEN would have been noise; the pin logic is genuinely tested, in the "
     "suite named here"),
    ("c97_stray_click_pins_height", ("web_ui.html",
                                     "      if (h === Math.round(startH)) { applyTextMax(); return; }",
                                     "      if (false) { applyTextMax(); return; }",
                                     "a grip click with no movement persists the current height"),
     "test_shell_render.py", "red",
     "how the bad pin got written in the first place: pointerup fires after a click, so a stray click "
     "on the handle froze the box and made every later CSS change invisible to the user"),
    # ── C9 syntax highlighting (v1.2.72). These four are the silent-failure modes: each one leaves
    # code rendering as plain text with no error anywhere, which is exactly how a highlighting
    # feature dies without anyone noticing for weeks.
    ("c98_lang_allowlist_bypassed", ("deskpilot.py",
                                     '    canon = _CODE_LANGS.get(str(hint or "").strip().lower())',
                                     '    canon = str(hint or "").strip().lower()',
                                     "any fence hint is passed straight through as a language"),
     "test_highlighting_c9.py", "red",
     "the cost bug: pygments' fuzzy lexer search costs 63.8 ms on a miss versus 0.008 ms on a hit, "
     "models emit arbitrary hints constantly, and this feeds a render path running at 20 Hz. It also "
     "makes the tag space unbounded"),
    ("c99_token_prefix_mismatch", ("transcript_html.py",
                                   '_TOKEN_FMT = _PygFormatter(nowrap=True, classprefix="tok-")',
                                   "_TOKEN_FMT = _PygFormatter(nowrap=True)",
                                   "the formatter drops the tok- prefix while the CSS keeps it"),
     "test_highlighting_c9.py", "red",
     "THE SILENT ONE: every generated rule targets .k while the HTML emits class=tok-k, so all code "
     "is uncoloured, nothing raises, and the app looks fine. This is the bug the class-agreement "
     "check exists to catch - I hit it while writing the feature"),
    ("c100_token_css_not_shipped", ("transcript_html.py",
                                    "        tok = _token_css()",
                                    "        tok = \"\"",
                                    "the boot stylesheet omits the token palette"),
     "test_highlighting_c9.py", "red",
     "spans are emitted with correct classes and no rules match them - identical symptom to c99, "
     "different cause, so both halves of the pipeline need pinning"),
    ("c101_pygments_treated_absent", ("transcript_html.py",
                                      "    _HAVE_PYGMENTS = True",
                                      "    _HAVE_PYGMENTS = False",
                                      "the capability flag is forced off after a successful import"),
     "test_highlighting_c9.py", "red",
     "proves the flag is load-bearing rather than decorative: the degraded path must be reachable "
     "and correct, and the installer bundles a hardcoded dependency list, so a machine without "
     "pygments is a real configuration, not a hypothetical"),
    ("c102_highlight_never_applied", ("transcript_html.py",
                                      "                if embeddable and lang:",
                                      "                if False:",
                                      "the emit site never calls the highlighter"),
     "test_highlighting_c9.py", "red",
     "wiring, not presence: the lexer, the palette and the allow-list can all be perfect while the "
     "one line that uses them is unreachable - the same shape as c73 and c77"),

    # ── C8: the artifact frame. The security claim IS the feature, so each containment layer gets
    # its own control: a sandbox attribute that no longer isolates looks identical on screen.
    ("c103_sandbox_same_origin", ("web_ui.html",
                                  '<iframe id="artFrame" sandbox="allow-scripts"',
                                  '<iframe id="artFrame" sandbox="allow-scripts allow-same-origin"',
                                  "sandbox regains allow-same-origin"),
     "test_artifacts_c8.py", "red",
     "THE keystone. allow-same-origin + allow-scripts is escapable: the frame can reach up through "
     "parent and walk the whole desktop app. It renders identically to the safe form, so only a "
     "behavioural check - can the parent read the frame, can the frame read the parent - catches it"),
    ("c104_csp_dropped", ("web_ui.html",
                          "const csp = '<meta http-equiv=\"Content-Security-Policy\" content=\"' "
                          "+ ART_CSP + '\">';",
                          "const csp = \"\";   // CONTROL",
                          "the CSP meta is no longer injected into the mounted document"),
     "test_artifacts_c8.py", "red",
     "the sandbox alone still lets the frame call out to the network; CSP default-src 'none' is the "
     "second layer, and ART_CSP staying defined while nothing uses it would pass any grep"),
    ("c105_lang_unescaped", ("transcript_html.py",
                             "attr = (' data-lang=\"%s\"' % html.escape(lang, quote=True)) "
                             "if lang else \"\"",
                             "attr = (' data-lang=\"%s\"' % lang) if lang else \"\"   # CONTROL",
                             "data-lang emitted raw instead of escaped"),
     "test_artifacts_c8.py", "red",
     "lang is read back off the buffer, not trusted from the producer: one quote character becomes "
     "an attribute-injection hole in the shell's own DOM. The allow-list makes it unreachable today, "
     "which is exactly why the check must be on the emit site and not on the list"),
    ("c106_whole_document_wrapped", ("web_ui.html",
                                     "if (/<html[\\s>]/i.test(body)) {",
                                     "if (false) {   // CONTROL",
                                     "the whole-document branch disabled, so a full page is wrapped"),
     "test_artifacts_c8.py", "red",
     "wrapping an author document nests <html> inside <body>; browsers repair it by hoisting and the "
     "author's own <style> can be dropped. This is the shape a model actually emits, so it is the "
     "common path, not an edge case"),

    # ── Batch 7: plan mode and the checklist. The wall and the KV claim are the two
    # things here that would survive every other kind of test unchanged.
    ("c107_plan_wall_removed", ("deskpilot.py",
                                "                if plan_tool_blocked(_chat, name):",
                                "                if False:   # CONTROL",
                                "the plan-mode execution wall is disabled"),
     "test_plan_mode_b7.py", "red",
     "THE keystone of A1. Everything else - the brief, the greyed chips, the toggle - is presentation; "
     "this three-line guard is the boundary. Remove it and the app tells the user it is planning while "
     "happily editing their files, which is worse than never having offered the mode"),
    ("c108_plan_filters_schemas", ("deskpilot.py",
                                   "enabled_tools = [s for n, s in TOOL_SCHEMAS.items() if _keep(n)]",
                                   "enabled_tools = [s for n, s in TOOL_SCHEMAS.items() if _keep(n)\n"
                                   "                               and not plan_tool_blocked(_chat, n)]",
                                   "plan mode withholds tool SCHEMAS instead of refusing at execution"),
     "test_plan_mode_b7.py", "red",
     "the tempting 'optimisation' that costs the whole prefix cache: the tools array sits at the front "
     "of the request and the local engine busts on ONE early byte there (measured: dropping one tool "
     "cached 0 tokens). Quecto sends the same array in every mode for the same reason. This control "
     "exists so nobody re-does it in six months"),
    ("c109_brief_at_the_front", ("deskpilot.py",
                                 "        parts.append(PLAN_BRIEF)",
                                 "        parts.insert(0, PLAN_BRIEF)",
                                 "the plan brief is prepended instead of appended"),
     "test_plan_mode_b7.py", "red",
     "same failure one layer down: a block that appears and disappears at the HEAD of the system "
     "message invalidates everything behind it on every toggle. Appended, flipping the mode costs "
     "only its own tokens"),
    ("c110_allowlist_becomes_denylist", ("deskpilot.py",
                                         "    return str(name) not in PLAN_ALLOWED_TOOLS",
                                         "    return str(name) in (\"write_local_file\", \"edit_local_file\")",
                                         "the allow-list is replaced by a short deny-list"),
     "test_plan_mode_b7.py", "red",
     "fails closed vs open, and it fails QUIETLY: run_shell, memory_note, set_project and every MCP "
     "tool would be granted to planning sessions, and a tool added next month is granted by default. "
     "The suite asserts an unknown future name is blocked, which is the only way to see this"),
    ("c111_approval_seeds_nothing", ("deskpilot.py",
                                     "            chat[\"todos\"] = [{\"text\": s, \"done\": False}"
                                     " for s in steps[:PLAN_STEPS_MAX]]",
                                     "            pass   # CONTROL",
                                     "approval turns plan mode off but seeds no checklist"),
     "test_plan_mode_b7.py", "red",
     "the half-state that matters: the model has permission to act and no record of what it was "
     "allowed to do, so the user's approval evaporates. Mode-off and checklist must be ONE mutation"),
    ("c112_anything_approves", ("deskpilot.py",
                                "        if not plan_answer_is_approve(ans):",
                                "        if False:   # CONTROL",
                                "any answer to the approval prompt is treated as approval"),
     "test_plan_mode_b7.py", "red",
     "'Keep planning' and 'dismiss' both become consent. The whole point of the prompt is that the "
     "user's refusal means something, and a comparison against a label is exactly the kind of check "
     "that rots when someone rewords the button"),
    ("c113_chip_tip_loses_the_reason", ("web_main.py",
                                        "            return \"\\U0001F4CB Plan mode refuses this tool "
                                        "until the plan is approved. \" + tip",
                                        "            return tip   # CONTROL",
                                        "a refused chip no longer says why it is grey"),
     "test_plan_mode_b7.py", "red",
     "the chip still greys out, so the feature LOOKS intact - but a greyed tool with no explanation "
     "reads as a broken app or a lost permission, and the user goes hunting in Settings"),
    ("c114_todo_text_unescaped", ("web_ui.html",
                                  '    + \'<span class="txt">\' + pEsc(t.text) + \'</span></div>\';',
                                  '    + \'<span class="txt">\' + t.text + \'</span></div>\';',
                                  "checklist text is injected as HTML instead of escaped"),
     "test_plan_mode_b7.py", "red",
     "the checklist is model-authored text rendered into the app's own DOM. Same class as the C8 "
     "artifact rule, one layer closer to home: escaping is not optional for anything the model wrote"),
    ("c115_plan_body_in_chrome", ("web_main.py",
                                  "        \"plan_chars\": len(app.plan_doc_of(chat)),",
                                  "        \"plan_chars\": len(app.plan_doc_of(chat)),\n"
                                  "        \"plan_doc\": app.plan_doc_of(chat),",
                                  "the plan body is shipped in chrome state"),
     "test_plan_mode_b7.py", "red",
     "chrome is rebuilt whenever it is dirty, including mid-stream at 20 Hz, and a plan can be 20 KB. "
     "It would work, feel fine on small plans, and then push a megabyte per second across the bridge "
     "on a real one. The size goes in the payload; the text is fetched when the tab is shown"),
    ("c116_pending_plan_not_adopted", ("deskpilot.py",
                                       "            self.chats[\"chats\"][cid][\"plan\"] = "
                                       "bool(self._pending_plan)",
                                       "            pass   # CONTROL",
                                       "a chat born from the welcome screen ignores the pending plan"),
     "test_plan_mode_b7.py", "red",
     "the toggle appears to work on the welcome screen and then the first message of the planned "
     "session runs with every tool live - the exact case a user hits first, because planning starts "
     "before there is a chat. Studio mode had this bug class already; the adoption block is why it "
     "does not repeat here"),

    # ── Batch 8: subagents. The child's wall and the run log are the two things here
    # that would survive every other kind of test unchanged.
    ("c117_child_wall_removed", ("deskpilot.py",
                                 # Batch 2 gave the predicate the workspace (re-pointed in Batch G)
                                 '                if not agent_tool_allowed(t["name"], ws["path"]):',
                                 "                if False:   # CONTROL",
                                 "the child loop stops refusing tools outside its allow-list"),
     "test_subagents_b8.py", "red",
     "THE keystone of A3. The child is OFFERED a read-only array, so this looks redundant, and the "
     "redundancy is the point: v1.1.77 proved a local model calls tools it was never offered, from "
     "memory of previous turns. Remove this and a subagent - a model the user is not watching - can "
     "write files and run commands, while every test of the array still passes"),
    ("c118_child_offers_everything", ("deskpilot.py",
                                      # Batch 2: the array is built from the two-tier set
                                      "        out = [s for n, s in TOOL_SCHEMAS.items() if n in allowed]",
                                      "        out = list(TOOL_SCHEMAS.values())   # CONTROL",
                                      "the child is offered the parent's full tool array"),
     "test_subagents_b8.py", "red",
     "the other half of the same boundary. c117 removes the refusal, this removes the offer; a "
     "feature with two independent layers needs a control on each, or the surviving layer hides the "
     "one you broke"),
    ("c119_allowlist_becomes_blanket_allow", ("deskpilot.py",
                                              # Batch 2: the second tier's line is the last word
                                              "    return bool(workspace) and n in AGENT_WRITE_TOOLS",
                                              "    return True   # CONTROL",
                                              "the allow-list predicate always says yes"),
     "test_subagents_b8.py", "red",
     "fails the same way plan mode's c110 does, and quietly: every tool including delegate_task "
     "becomes available to a child, so nesting returns and the exclusions that exist for stated "
     "reasons (clipboard, screen, ledger, external API budget) all evaporate at once"),
    ("c120_no_per_turn_cap", ("deskpilot.py",
                              '        if getattr(self, "_delegate_calls_this_turn", 0) >= AGENT_MAX_CALLS_PER_TURN:',
                              "        if False:   # CONTROL",
                              "the per-turn subagent budget is not enforced"),
     "test_subagents_b8.py", "red",
     "a model that likes this tool can spawn a child per step, and each child is a whole "
     "sub-conversation queued on a single-slot engine. Without the cap the failure mode is a turn "
     "that appears to hang, which is the worst possible symptom on this app"),
    ("c121_run_log_uncapped", ("deskpilot.py",
                               # Batch D: the write moved to _agent_row_put and replaces a row by id
                               # Batch G: every writer cuts through ONE helper - the cut used to be
                               # repeated at three sites, so removing one proved nothing
                               "    return list(rows)[:AGENT_RUNS_KEEP]",
                               "    return list(rows)   # CONTROL",
                               "the run log grows without bound on the chat record"),
     "test_subagents_b8.py", "red",
     "each row stores a report body up to AGENT_REPORT_KEEP_CHARS, so an unbounded log is unbounded "
     "chat-record weight in a file that already took 0.72s to save at 65 MB. This is the control here "
     "that protects the store rather than the feature"),
    ("c122_preview_reads_sanitised_view", ("deskpilot.py",
                                           '                    body = str(raw_row.get("report") or "")',
                                           '                    body = ""   # CONTROL',
                                           "the card preview is built from the body-stripped view"),
     "test_subagents_b8.py", "red",
     "NOT a hypothetical - this is the bug I actually wrote in the first draft of _panel_agents. It "
     "called agents_of(), which deliberately drops the report body, then asked each row for the "
     "report, so every preview would have been silently blank while the tab looked fully wired. The "
     "control exists so the sanitised/raw distinction cannot be collapsed again by someone tidying "
     "the two readers into one"),
    ("c123_agents_absent_from_chrome", ("web_main.py",
                                        '        "panel_agents": self._panel_agents(chat),',
                                        "        # CONTROL: key dropped",
                                        "the run rows are not shipped in chrome state"),
     "test_subagents_b8.py", "red",
     "the tab would render its empty state forever with runs in the store - and because the empty "
     "state is CORRECT for a chat with no runs, nothing else would look wrong"),
    ("c124_card_click_falls_through", ("web_ui.html",
                                       "    if (card.dataset.run !== undefined) {",
                                       "    if (false) {   // CONTROL",
                                       "an Agents card no longer opens its report"),
     "test_subagents_b8.py", "red",
     "the card carries neither data-idx nor data-turn, so it falls through to the Files/diff branch "
     "and the page tries to open a DIFF for a subagent run. Ordering bug: the data-run branch must "
     "be tested before the data-idx one, which is exactly what this control breaks"),
    ("c125_copy_only_knows_the_terminal", ("web_ui.html",
                                           '        || $("panelBody").querySelector(".arep");',
                                           "        || null;",
                                           "copy stops working on an agent report"),
     "test_subagents_b8.py", "red",
     "the shared .scopy handler looks up .sterm (the Shell terminal). Widen it or the button "
     "renders, is clickable, and does nothing - a dead control is worse than an absent one, because "
     "the user assumes they copied"),
    ("c126_agents_tab_not_dispatched", ("web_ui.html",
                                        # agent-team Batch C made the branch multi-line (it keeps
                                        # the transcript's scroll place); the control still turns
                                        # the dispatch off, braces balanced.
                                        '  if (tab === "agents") {\n    /* Batch C: a repaint rebuilds',
                                        '  if (false) {   // CONTROL\n    /* Batch C: a repaint rebuilds',
                                        "the Agents tab is live in the markup but renders nothing of its own"),
     "test_subagents_b8.py", "red",
     "the split this pins: a tab can be registered in PANEL_TABS, have a button, a badge and a "
     "renderer function, and still show another tab's content because the dispatcher never mentions "
     "it. Presence again, not wiring"),
    ("c127_badge_never_shown", ("web_ui.html",
                                '  setCount("cAgents", (S.panel_agents || []).filter(agentActive).length);',
                                "  // CONTROL: badge not updated",
                                "the Agents badge stays hidden"),
     "test_panel_render.py", "red",
     "the run happens off-camera by design, so the count of agents at work is how it becomes "
     "visible at all"),
    # ── batch 10 (A4): background shells ─────────────────────────────────────
    # Single-line anchors throughout, each verified to match exactly once before being written
    # here: break_it aborts when an anchor does not match exactly once, so an unverified anchor is
    # a control that silently never runs, which is worse than no control because it reads as
    # coverage. c128/c129 are the important pair - one restores "never repaints", the other
    # "repaints every cycle", and they fail DIFFERENT checks in the same suite, so a suite holding
    # only one of the two checks would be exposed here.
    ("c128_bg_tick_never_notices", ("deskpilot.py", "                done = True",
                                    "                pass  # CONTROL",
                                    "a finishing command no longer repaints anything"),
     "test_background_b10.py", "red",
     "the lazy registry would keep reading 'running' forever for a dev server that exited while the "
     "user was idle - a panel that lies about the one thing it exists to show"),
    ("c129_bg_tick_repaints_always", ("deskpilot.py", "                seen.discard(k)",
                                      "                pass  # CONTROL: stays pending",
                                      "the transition edge is never consumed"),
     "test_background_b10.py", "red",
     "with the job stuck in _bg_seen every pump cycle marks chrome dirty: a 20 Hz chrome rebuild "
     "for as long as any job lives, the exact streaming cost the main-window port made a kill-gate "
     "over. The suite's 'only ONCE' check is what holds that line"),
    ("c130_bg_tick_not_wired", ("deskpilot.py", "                self._bg_tick()",
                                "                pass  # CONTROL",
                                "the tick is defined but never called"),
     "test_background_b10.py", "red",
     "the classic presence-not-wiring gap: every direct call in the suite still passes because the "
     "method works perfectly, while the running app never calls it. Only the pump call-site check "
     "can see this, which is why it asserts the enclosing function and not just the string"),
    ("c131_bg_rows_leak_across_chats", ("deskpilot.py", "        if not chat_id:",
                                        "        if False:",
                                        "an empty chat id means 'no filter' again"),
     "test_background_b10.py", "red",
     "A REAL bug this batch shipped with, found by reading rather than by testing: both callers "
     "pass `... or \"\"`, so on the welcome screen the Shell tab and the processes tool listed "
     "EVERY conversation's background commands - and offered to stop them"),
    ("c132_bg_kill_ignores_ownership", ("web_main.py",
                                        '            if job.chat_id != (self.w.current_chat_id or ""):',
                                        "            if False:",
                                        "the panel can stop another conversation's job"),
     "test_background_b10.py", "red",
     "_bg_kill has no chat filter of its own (the tool path adds one), so the bridge is the only "
     "thing standing between a stale card and stopping a process the user cannot even see"),
    ("c133_bg_rows_not_in_chrome", ("web_main.py",
                                    '        "panel_bg": self._bg_rows(self.current_chat_id or ""),',
                                    "        # CONTROL: live rows not shipped",
                                    "the live rows never reach the page"),
     "test_background_b10.py", "red",
     "the tab would show only the historical log and look entirely healthy, because an empty live "
     "section is the CORRECT rendering for a chat with no background jobs"),
    # The FIRST version of this control deleted the `.length` term and came back GREEN,
    # which was the suite being right: a second term in the same signature encodes each
    # row's state and notices a finish on its own. A control that cannot fail proves
    # nothing, so it now targets the state-bearing line itself, replaced with a constant so
    # every row hashes the same whatever it is doing. Parens stay balanced on purpose -
    # breaking JS syntax would fail the suite for a reason unrelated to the check.
    ("c134_bg_sig_state_frozen", ("web_ui.html",
                                  '              + (x.running ? "r" : x.killed ? "k" : String(x.rc))).join(","),',
                                  '              + "r").join(","),',
                                  "every live row hashes to the same state, whatever it does"),
     "test_background_render_b10.py", "red",
     "the repaint guard would keep skipping while a job changed state, so the card would sit on "
     "'running' until something unrelated moved the signature - the bug the signature term exists "
     "to prevent"),
    ("c135_bg_orphan_unreachable", ("web_ui.html",
                                    '  const bgHtml = (live.length || panelBgSel !== null) ? bgSectionHtml(live) : "";',
                                    '  const bgHtml = live.length ? bgSectionHtml(live) : "";',
                                    "the live section stops rendering once its last job is reaped"),
     "test_background_render_b10.py", "red",
     "NOT HYPOTHETICAL - this is what patch F actually shipped. bgSectionHtml ends with a guard "
     "that renders the open detail when its card has vanished, and this line meant the function was "
     "never called in that case, so the guard was dead code. Reading the source showed the guard "
     "present and correct-looking; only the rendered page showed it was unreachable, and a click on "
     "a reaped job read as doing nothing"),
    ("c136_stop_opens_the_card", ("web_ui.html", "    if (sk) {",
                                  "    if (false) {   // CONTROL",
                                  "the stop control is not dispatched"),
     "test_background_render_b10.py", "red",
     "also shipped this way in the first draft: 'stop' sits INSIDE a live card, so without matching "
     "it before the .p-card lookup the click opened the card's output instead of stopping the "
     "process - a control that does the opposite of its label"),
    ("c137_delete_chat_leaks_jobs", ("deskpilot.py", "            self._bg_reap_all(cid)",
                                     "            pass  # CONTROL",
                                     "deleting a conversation leaves its commands running"),
     "test_background_b10.py", "red",
     "rows are filtered by chat id, so an orphaned job keeps consuming the machine while being "
     "invisible AND unkillable until the app closes - the failure mode a user blames on Windows"),
    ("c138_badge_ignores_live", ("web_ui.html",
                                 '  setCount("cShell", runs(S.panel_live) + runs(S.panel_bg));',
                                 '  setCount("cShell", runs(S.panel_live));',
                                 "the Activity number stops counting background commands"),
     "test_background_render_b10.py", "red",
     "the badge is the only signal on a closed tab, so a job running in a conversation the user "
     "scrolled away from would be invisible until they opened it"),
    # ── D2/D3: the untrusted-content and stale-tool prompt guard ─────────────
    # These target the four properties that make it a guard rather than a paragraph. A suite that
    # only asked "is the text in the prompt" would stay green through every one of them, which is
    # why c139 is the important one: it keeps the text in the file and still breaks the guarantee.
    ("c139_guard_rides_the_persona", ("deskpilot.py", '        "guard": SP_GUARD_TEXT,',
                                      '        "guard": SP_GUARD_TEXT if _persona_block(s) else "",',
                                      "the guard disappears when the Prompt toggle is off"),
     "test_prompt_guard_d23.py", "red",
     "THE LOAD-BEARING ONE. The guard is a separate managed block precisely because the Prompt "
     "toggle gates the persona only; this makes it conditional on the same switch, so unchecking "
     "Prompt silently removes an injection guard while the text is still sitting in the file. Only "
     "the toggle check can see it - a presence check stays green"),
    ("c140_guard_not_a_managed_kind", ("deskpilot.py",
                                       'SP_KINDS = ("workspace", "search", "scraper", "skills", "memory", "guard", "persona")',
                                       'SP_KINDS = ("workspace", "search", "scraper", "skills", "memory", "persona")',
                                       "guard is no longer a managed block kind"),
     "test_prompt_guard_d23.py", "red",
     "the body stays in _sp_inline_bodies and the constant still exists, so reading the source looks "
     "fine - the block is simply never written because sync only iterates SP_KINDS"),
    ("c141_guard_interpolates_a_setting", ("deskpilot.py", '        "guard": SP_GUARD_TEXT,',
                                           '        "guard": SP_GUARD_TEXT + " " + str(s.get("file_workspace") or ""),',
                                           "the guard text now varies with the workspace setting"),
     "test_prompt_guard_d23.py", "red",
     "the system message is the front of the KV prefix, so anything interpolated there re-busts the "
     "cache every time that setting changes - the exact failure this project measures instead of "
     "arguing about. The guard is a constant so it costs one bust, ever"),
    ("c142_guard_leaks_into_studio_full", ("deskpilot.py",
                                           '    return {"role": "system", "content": STUDIO_SYSTEM_PROMPT}',
                                           '    return {"role": "system", "content": STUDIO_SYSTEM_PROMPT + SP_GUARD_TEXT}',
                                           "Studio full gains the guard text"),
     "test_prompt_guard_d23.py", "red",
     "Studio 'full' is pinned by an identity test to one exact string and 'pure' returns None by "
     "owner decision; adding the guard there breaks both contracts for a mode that already withholds "
     "tools. Recorded as a deliberate choice, so it must fail if someone changes it by accident"),
    # ── B3: the per-project command-prefix allowlist ─────────────────────────
    # B3 weakens a security control, so its controls target the rules that stop it becoming a
    # bypass. Each one is a single-line edit that keeps the file compiling: a control that breaks
    # syntax "fails" for a reason unrelated to the check it names.
    ("c143_b3_allows_compound", ("deskpilot.py",
                                 "    if any(sep in cmd for sep in SHELL_SEPARATORS):",
                                 "    if False:",
                                 "a prefix can approve a chained command again"),
     "test_shell_allowlist_b3.py", "red",
     "the whole reason this is not a plain startswith: `git status && rmdir /s /q C:` starts with "
     "git status. run_shell's docstring records that a command DENYLIST was rejected as trivially "
     "bypassable - an allowlist matched naively is the same mistake pointing the other way, and "
     "worse because it looks like a control"),
    ("c144_b3_no_word_boundary", ("deskpilot.py", "        if rest and not rest[0].isspace():",
                                  "        if False:",
                                  "a prefix no longer has to end at a word boundary"),
     "test_shell_allowlist_b3.py", "red",
     "without it a `git` entry approves `gitleaks detect` and an `npm` entry approves `npmx`, so "
     "shortening an entry silently widens it far past what the user typed"),
    ("c145_b3_fails_open", ("deskpilot.py",
                            '                _b3_skip = ""        # fail CLOSED: a broken allowlist goes to the modal',
                            '                _b3_skip = "*"       # CONTROL: fail open',
                            "a broken allowlist approves instead of asking"),
     "test_shell_allowlist_b3.py", "red",
     "a malformed or throwing allowlist must degrade to the modal. Failing open means a corrupted "
     "settings file silently grants every command - the exact inversion a security feature must not "
     "have"),
    ("c146_b3_not_shell_only", ("deskpilot.py", '        if perm == "ask" and name in SHELL_TOOLS:',
                                '        if perm == "ask":',
                                "the allowlist applies to every tool, not just the shell ones"),
     "test_shell_allowlist_b3.py", "red",
     "a command allowlist that also matches non-shell tools turns into a general permission bypass: "
     "any tool whose first argument happens to match a prefix would skip the modal"),
    ("c147_b3_ignores_project", ("deskpilot.py",
                                 'self._ctx_project(), []))',
                                 '"", []))',
                                 "entries stop applying to their own project"),
     "test_shell_allowlist_b3.py", "red",
     "the feature is per-project on purpose: approving `git status` while working in one project must "
     "not approve it in every project. Looking up an empty key drops the scoping entirely"),
    ("c148_b3_default_not_empty", ("deskpilot.py", '    "shell_allowlist":   [],',
                                   '    "shell_allowlist":   ["*::git"],',
                                   "the allowlist ships pre-populated"),
     "test_shell_allowlist_b3.py", "red",
     "installing a feature that skips permission prompts must change nothing until the user opts in. "
     "A shipped default entry is an approval the user never gave"),
 # ── v1.2.79: the phantom gap under a collapsed drawer (owner screenshot 2026-11-12)
 ("c149_blank_inside_collapsed_drawer", ("transcript_html.py",
  '            return self._elided(ln.get("nl_tags") or ())',
  '            return False  # CONTROL: the phantom-gap bug, back',
  "a span-less line is never hidden again"),
  "test_drawer_gap.py", "red",
  "THE REPORTED DEFECT: every paragraph break inside a collapsed reasoning drawer emits a ~25px "
  "blank div, so 'Thought for 4.8s' is followed by hundreds of pixels of empty transcript"),
 # ── v1.2.80: the four owner-requested panel/composer changes ────────────────
 ("c150_shell_card_loses_its_time", ("web_ui.html",
  '    if (x.when) bits.push(x.when);',
  '    // CONTROL: the when-term dropped from the meta line',
  "the card shows no timestamp again"),
  "test_panel_polish.py", "red",
  "the Shell-tab time the owner asked for is computed by the backend but never rendered"),
 ("c151_copy_button_back_on_running", ("web_ui.html",
  '    if (pre.textContent.trim() === "Running\u2026") return;',
  '    // CONTROL: guard removed, so the placeholder gets a copy button again',
  "decorate() offers copy on the in-flight box"),
  "test_panel_polish.py", "red",
  "the exact defect in the owner's screenshot: a copy button on a box whose whole content is "
  "'Running\u2026'. Note the ellipsis is U+2026 - a three-dot literal here would never match and "
  "the control would pass while the bug shipped"),
 ("c152_ctx_all_number_drifts_left", ("web_ui.html",
  '.ctx-all{ display:flex; align-items:baseline; justify-content:flex-end; margin:12px 0 6px;',
  '.ctx-all{ display:flex; align-items:baseline; justify-content:space-between; margin:12px 0 6px;',
  "one flex child under space-between parks at the left"),
  "test_panel_polish.py", "red",
  "removing the 'All windows' label WITHOUT the flex fix slides the total across the panel - the "
  "defect a source-only check would have missed, since the property still reads valid"),
 ("c153_icons_swapped_back", ("web_ui.html",
  '            <button class="icon-action" id="attach" title="Attach files">\U0001f4ce</button>\n'
  '            <button class="icon-action" id="edit" title="Edit and resend your last message">'
  '&#9998;</button>',
  '            <button class="icon-action" id="edit" title="Edit and resend your last message">'
  '&#9998;</button>\n'
  '            <button class="icon-action" id="attach" title="Attach files">\U0001f4ce</button>',
  "markup order restored to the pre-swap one"),
  "test_panel_polish.py", "red",
  "the requested swap silently reverted - markup order is the visual order here, so nothing else "
  "would notice"),
 # ── batch 11: the Live tab ──────────────────────────────────────────
 ("c154_live_sig_term_inert", ("web_ui.html",
  '          (S.panel_live || []).map(x => x.id + ":" + x.state + ":" + x.bytes).join(","),',
  '          (S.panel_live || []).map(x => x.id + ":" + x.state).join(","),',
  "the signature stops tracking bytes, so a growing tail never repaints"),
  "test_live_render.py", "red",
  "THE HEADLINE DEFECT OF THIS BATCH: one running command is one row forever, so a term built on "
  "row count or state is INERT - the tab would show the first chunk and freeze while the process "
  "kept producing, which is indistinguishable from 'the command is quiet'. Same shape as c134"),
 # Single-line anchor: this file is CRLF, and an anchor spanning a line break has to embed \r\n to
 # match, so the convention throughout this table is one line. A two-line draft of this control
 # silently failed to apply and the gate reported "could not apply the control".
 ("c155_publish_hook_removed", ("deskpilot.py",
  '                            _run.publish(b)',
  '                            pass  # CONTROL: output buffered into the cap, never published',
  "the registry stays empty until the command exits"),
  "test_live_tab.py", "red",
  "PROVES THE STREAMING CHECK IS NOT SATISFIED BY BUFFERING. Every other assertion in the backend "
  "suite passes on an implementation that publishes only at the end; only 'bytes grow while the "
  "process is alive' separates the two, and this control is what proves that check bites"),
 ("c156_live_containment_removed", ("deskpilot.py",
  '        if run.chat_id != (self.current_chat_id or ""):',
  '        if False:',
  "any chat can fetch any other chat's command output by id"),
  "test_live_tab.py", "red",
  "the ids are trivially guessable (lv1, lv2...), so dropping this turns the panel into a way to "
  "read another conversation's command output. Batch 10 shipped the equivalent hole as c131"),
 # ── batch 11 post-ship fixes (v1.2.82), all three from the owner using the real app ──
 ("c157_live_no_auto_expand", ("web_ui.html",
  '    autoExpandLive();',
  '    // CONTROL',
  "the running card no longer opens itself"),
  "test_live_render.py", "red",
  "the owner's complaint verbatim: a 'live view' that starts collapsed shows nothing live until you "
  "click, and the backend cannot fix it because which card is open is page state"),
 ("c158_finished_card_never_fetched", ("web_ui.html",
  '            && (!loaded || sel.state === "running" || !panelLiveSettled[panelLiveSel]);',
  '            && (sel.state === "running");',
  "a finished card fetches nothing and sits on 'loading…' forever"),
  "test_live_render.py", "red",
  "the defect the owner's screenshot showed. Batch 11 keeps finished rows so you can read what a "
  "command did, but the poll gated on running, so the row was kept and its output was not - and the "
  "same gate dropping the drain loses the FINAL chunk of every command, usually the error line"),
 ("c159_attachment_only_send_blocked", ("web_ui.html",
  '  if (!msg.trim() && !(S.attachments || []).length) return;',
  '  if (!msg.trim()) return;',
  "an attachment with no typed text is refused"),
  "test_live_render.py", "red",
  "the owner's report: the picker accepted the file, the chip sat there looking ready, and Send did "
  "nothing - the backend has always allowed an empty message with attachments, so this one line was "
  "the only gate"),
 # ── v1.2.83: the quote popover's anchor point ─────────────────────────
 ("c160_quote_pop_at_selection_end", ("web_ui.html",
  "    x = qLastMouse.x - 12;              // under the caret, not out at the selection's end",
  '    x = rect.right - w;  // CONTROL: the old end-of-selection formula',
  "the box jumps to the right margin when the range grows on mouseup"),
  "test_quote_anchor.py", "red",
  "the owner's screenshot: Range.getBoundingClientRect() is the UNION of every line box, so "
  "rect.right is the rightmost line of the paragraph. The box tracked the mouse during the drag "
  "(one short line) and snapped right the instant the selection became multi-line. Only a "
  "painted-geometry check can see this - the source still reads correctly either way"),
 # ── v1.2.84: C5 per-message meta, and the bubble corner rule ──────────────
 ("c161_tool_dur_overwritten_by_turn", ("deskpilot.py",
  '                                 "dur": _tool_dur,',
  '                                 **turn_meta(t0, usage),\n'
  '                                 "dur": _tool_dur,',
  "the tool append gains a turn_meta spread before its own dur"),
  "test_c5_meta.py", "red",
  "THE TRAP THIS BATCH WAS BUILT AROUND. All 8 sites share one identical ts tail, so a single "
  "allow_multiple edit would have hit the tool append too - and a duplicate key in a dict literal "
  "takes the LAST value, so every tool's real duration would silently become the turn's. The Shell "
  "tab would still show a duration; it would just be the wrong one for every command"),
 ("c162_footer_only_on_replay", ("deskpilot.py",
  '        f = turn_footer_text(meta)',
  '        f = ""  # CONTROL: replay stops writing the footer; live still does',
  "replay stops writing the footer while live still does"),
  "test_c5_meta.py", "red",
  "the live/replay divergence this project has a whole suite about: a turn would show its tokens "
  "and duration while streaming, then lose them the moment the chat is reopened"),
 ("c163_bubble_seam_uses_last_child", ("web_ui.html",
  '.transcript .turn.user > :not(.user_hdr):not(.blank):has(+ :not(.user_hdr):not(.blank)){',
  '.transcript .turn.user > :not(.user_hdr):not(.blank):not(:last-child){',
  "a trailing spacer squares the bottom corners under an invisible element"),
  "test_bubble_radius.py", "red",
  "the owner's screenshot: identical-looking messages rendered with different corners, because "
  ":last-child is about DOM position and not about whether another BUBBLE follows. The old rule "
  "was valid CSS and reads fine either way - only computed radius on the painted element "
  "distinguishes them"),
 ("c164_bubble_bottom_right_tail", ("web_ui.html",
  'border-radius:14px;  /* all four equal',
  'border-radius:14px 14px 4px 14px;  /* all four equal',
  "the base rule carries a 4px bottom-right 'tail'"),
 "test_bubble_radius.py", "red",
 "the owner's SECOND screenshot, corner circled: 'the lower right is still not like the other 3 "
 "corners'. The dangerous shape - 4px is NOT zero, so the suite's original rounded() helper "
 "(all(not startswith('0'))) reported it as fine and the whole suite stayed GREEN on the defect. "
 "Only an EQUALITY assertion across the four corners sees an asymmetric-but-nonzero radius; a "
 "check that hunts for zero is blind to it"),
 ("c165_status_pill_never_written", ("web_ui.html",
  '  $("t-status").textContent = stTxt;',
  '  // $("t-status").textContent = stTxt;',
  "the pill exists but is never written from chrome state"),
 "test_status_pill.py", "red",
 "the exact shape of the original port omission, and the reason this feature could stay broken "
 "for the whole life of the web shell: the element, the CSS and the backend key each look fine in "
 "isolation, and _chrome_state() had been pushing 'status' at 20 Hz into nothing since day one. "
 "Only a check that asserts the PAINTED TEXT equals what the backend sent sees the missing link"),
 ("c166_welcome_body_inherits_header_role", ("transcript_html.py",
  '                role = last_hdr',
  '                role = role',
  "the body-line header inheritance is removed"),
 "test_welcome_role.py", "red",
 "the welcome greeting goes back into a user bubble. body is shared by user text AND the welcome, "
 "so without the header-inheritance branch the per-line tag test cannot tell them apart - this is "
 "the exact defect the owner screenshotted 2026-11-13"),
 ("c167_proj_label_grey_again", ("web_ui.html",
  '.proj{color:var(--success);',
  '.proj{color:var(--dim);',
  "the project label falls back to the old gray"),
 "test_welcome_role.py", "red",
 "the owner asked for green specifically because gray read as decoration next to the chat title; "
 "a colour change with no assertion behind it is just a suggestion"),
 ("c169_proj_label_bare_separator", ("web_ui.html",
  'S.project ? "Project: " + S.project : ""',
  'S.project ? "\u00b7 " + S.project : ""',
  "the label reverts to a bare middle-dot separator with no word"),
 "test_welcome_role.py", "red",
 "the owner asked for the WORD 'Project:' specifically after seeing .87 on screen. The bare "
 "separator is what made the label read as decoration in the first place and nearly got it "
 "deleted, so a colour-only assertion would have let this exact miss through - which it did, "
 "once: .87 shipped green-but-unlabelled and the owner had to ask again"),
 ("c168_pill_ignores_busy", ("web_ui.html",
  'const stTxt = S.busy ? (S.status || "") : "";',
  'const stTxt = (S.status || "");',
  "the pill renders whatever status is cached, busy or not"),
 "test_status_pill.py", "red",
 "the idle-stale case: _set_status keeps the last write forever, so without the busy gate the "
 "MCP-connect line sits in the slot all session and reads as a stuck 'thinking' - the owner's "
 "'nothing in it if idle' rule, pinned"),
 ("c170_question_expires_again", ("web_dialogs.py",
  '        deadline = None if timeout is None else time.monotonic() + timeout\n'
  '        while deadline is None or time.monotonic() < deadline:',
  '        deadline = time.monotonic() + timeout\n'
  '        while time.monotonic() < deadline:',
  "the wait goes back to a hard deadline"),
 "test_ctxmenu_ask.py", "red",
 "the owner's actual complaint: an away-from-keyboard question died at 300 s and the app reported "
 "'NOT ANSWERED'. Reverting the deadline makes _ask(None) raise TypeError inside the worker, so the "
 "threaded check sees the wait end without an answer - a behavioural break, not just a grep. "
 "Note the source check alone would NOT have caught a subtler regression: a 999999 s timeout is "
 "still a timeout and no test can wait it out, which is why the suite asserts the loop STRUCTURE"),
 ("c171_right_click_dead_again", ("web_ui.html",
  '    show(e.clientX, e.clientY, items);',
  '    show(e.clientX, e.clientY, []);',
  "the menu is built but never displayed"),
 "test_ctxmenu_ask.py", "red",
 "right-click did nothing anywhere in the app, which is what the owner reported. The handler still "
 "runs and still calls preventDefault, so a source grep for 'contextmenu' passes while the feature "
 "is dead - only the painted menu box distinguishes them"),
 ("c172_menu_shows_over_chrome", ("web_ui.html",
  '      return;   // nothing to do here: stay inert rather than showing an empty menu',
  '      items.push(item("Copy", copySel));',
  "right-click on chrome pops a menu with nothing to copy"),
 "test_ctxmenu_ask.py", "red",
 "the inert case is a feature: an empty or useless menu over the top bar is worse than no menu, and "
 "a suite that only tests where the menu DOES appear would pass with it appearing everywhere"),
 ("c173_timeout_still_reads_as_denial", ("deskpilot.py",
  '                if _dec.get("timeout"):',
  '                if False:',
  "the caller stops distinguishing an unanswered prompt from a refusal"),
 "test_perm_timeout.py", "red",
 "the exact defect the owner reported: a prompt that expired unanswered was reported as 'the user "
 "DENIED this - a decision, not a technical failure', so an owner who stepped away came back to a "
 "model that believed it had been refused. Nothing is granted either way - only the explanation "
 "changes, which is why the suite pins the two TEXTS as different, not just the return value"),
 ("c174_web_modal_blind_to_timeout", ("web_main.py",
  '                    decision["timeout"] = True',
  '                    pass',
  "the web modal stops flagging an unanswered prompt"),
 "test_perm_timeout.py", "red",
 "web_main is the path the SHIPPED app takes, so a Tk-only fix would have looked complete and done "
 "nothing for the owner. askpermission returns None for both a cancel and a timeout, so the modal "
 "must consult closed/stop_event itself to tell them apart"),
 ("c175_no_anti_spam_cap", ("deskpilot.py",
  '            if name in (self._ctx_unanswered() or []):',
  '            if False:',
  "the per-turn unanswered cap is removed"),
 "test_perm_timeout.py", "red",
 "the owner asked for no re-ask spam explicitly. Without the cap a model that retries the same "
 "tool every step opens a fresh modal each time - one missed dialog becomes an interrogation"),
 ("c176_unans_leaks_to_server", ("deskpilot.py",
  'APP_LOCAL_MSG_KEYS = ("ts", "steered", "tnote", "finish_reason", "dur", "toks", "unans",',
  'APP_LOCAL_MSG_KEYS = ("ts", "steered", "tnote", "finish_reason", "dur", "toks",',
  "unans is no longer stripped before sending"),
 "test_perm_timeout.py", "red",
 "strict OpenAI-compatible servers reject unknown message keys, so an app-local key missing from "
 "this tuple breaks the request. The same class as finish_reason and dur before they were added"),
 ("c177_question_branch_after_needstext", ("web_ui.html",
  '  else if (p.kind === "question") {\n    /* Options answer with their own label',
  '  else if (false && p.kind === "question") {\n    /* Options answer with their own label',
  "the question branch is unreachable, so needsText renders Cancel/OK instead"),
 "test_modal_buttons.py", "red",
 "the bug the owner found by asking 'why is it coming back keep planning? There must be a bug?'. "
 "needsText is TRUE for kind==question, so testing it first swallowed every question dialog: plan "
 "approval had no Approve button to click and the only possible answer was OK-on-an-empty-input, "
 "reported back as 'the user chose to keep planning'. The A9 tests never caught it because they "
 "assert the Python side - nothing ever looked at the buttons actually rendered"),
 ("c178_approve_label_sliced_with_space", ("deskpilot.py",
  '    return s.startswith("approve") or s in ("yes", "y", "ok", "okay", "go", "do it",',
  '    return s.startswith("approve ") or s in ("yes", "y", "ok", "okay", "go", "do it",',
  "the approval match goes back to a sliced prefix carrying a trailing space"),
 "test_modal_buttons.py", "red",
 "the SECOND stacked bug, proven by the owner's screenshot: they typed 'approved', clicked OK, and "
 "it still came back 'keep planning'. PLAN_APPROVE_LABEL[:8] is 'Approve ' WITH A TRAILING SPACE, so "
 "'approved' cannot match it. Slicing a label to a fixed length silently depends on where the slice "
 "lands - and each bug hid the other: with no buttons rendered you could not discover that typing "
 "would have been rejected too"),
 ("c179_transcript_guard_reads_live_dom", ("web_ui.html",
  '  if (html === trHtml) return;',
  '  if (tr.innerHTML === html) return;',
  "the guard compares the mutated live DOM again, so it never fires"),
 "test_transcript_stable.py", "red",
 "decorate() mutates the DOM after assignment, so innerHTML never equals the next rendered string "
 "and the whole transcript was rebuilt ~20x/sec. That detached the node a drag-selection was "
 "anchored to and Chromium extended the selection to the top - the owner's 'selects everything "
 "above it'. Invisible to every content assertion, because content is identical after a rebuild; "
 "only node identity sees it"),
 ("c180_menu_closes_on_autoscroll", ("web_ui.html",
  'addEventListener("wheel", hideMenu, {passive: true});',
  'addEventListener("scroll", hideMenu, true);',
  "the menu dismisses itself on any scroll, including a programmatic one"),
 "test_chime_menu.py", "red",
 "my own v1.2.89 defect, shown in the owner's recording: the transcript auto-scrolls while a turn "
 "streams, so the menu closed a frame after opening whenever the chat was moving and only stayed "
 "open when it was still. scroll fires for programmatic scrollTop changes; wheel is user input only"),

 # ── v1.2.92: composer spellcheck CORRECTIONS. The complaint was a squiggle with
 # nothing to act on it, so every control here attacks the correction path, not the
 # marker - a build that only underlines still has a perfectly working menu.
 ("c181_suggestions_never_offered", ("web_ui.html",
  '    if (inBox) addSuggestions(t, t.value, t.selectionStart);',
  '    if (false) addSuggestions(t, t.value, t.selectionStart);   // CONTROL',
  "the menu opens but never asks the engine for corrections"),
 "test_spell_composer.py", "red",
 "the owner's exact complaint restated as a mechanism: a red squiggle with no way to act on it. "
 "The menu still opens, still lists Cut/Copy/Paste, still calls preventDefault - so every "
 "pre-existing menu assertion passes with the feature dead. Only a check that WAITS for the bridge "
 "answer separates the two builds, which is why this suite polls instead of reading once"),
 ("c182_suggestions_reversed", ("web_ui.html",
  '      menu.prepend(...head);',
  '      menu.prepend(...head.reverse());   // CONTROL',
  "the suggestion list is prepended reversed"),
 "test_spell_composer.py", "red",
 "prepend() already inserts left-to-right in argument order, so the .reverse() I wrote first is a "
 "plausible-looking idiom that puts the WORST candidate on top and parks the separator above the "
 "words. Both halves are caught: rank order and the separator count"),
 ("c183_caret_ignored", ("web_main.py",
  '        if s <= off <= e:',
  '        if True:   # CONTROL',
  "the first flagged word is returned regardless of where the caret is"),
 "test_spell_composer.py", "red",
 "the menu is anchored to the CARET, not the mouse: Chromium moves the caret to a right-click that "
 "lands outside the selection before contextmenu fires, so the word under the pointer IS the word "
 "at selectionStart. Drop the range test and right-clicking a correctly-spelled word offers "
 "corrections for a DIFFERENT word further up the draft - confidently wrong, worse than silent. "
 "Caught behaviourally by the caret-on-a-good-word check, not by a grep"),
 ("c184_engine_built_on_caller_thread", ("web_main.py",
  '        threading.Thread(target=_build, daemon=True).start()',
  '        _build()   # CONTROL',
  "the 23 MB dictionary is built inline on the bridge thread"),
 "test_spell_composer.py", "red",
 "STRUCTURAL pin, stated plainly because nothing here measures it: the first right-click of a "
 "session would block pywebview's bridge thread for a few hundred ms, and the bridge serves EVERY "
 "page call, so the whole UI hitches on a spellcheck. The Tk build hides this by building at "
 "startup; the web shell has no startup hook for it, so off-thread is the only correct shape and "
 "the grep is what protects it"),

 # ── v1.2.94: hold the transcript repaint while the reader has a selection. The
 # v1.2.91 guard only covers IDENTICAL html, so every control here pushes CHANGED
 # html - a suite that only tests identical pushes cannot see any of these.
 ("c185_no_hold_while_selecting", ("web_ui.html",
  '  if (readingSelected()) { pendingHtml = html; return; }   // hold it; paint on release',
  '  if (false) { pendingHtml = html; return; }   // CONTROL',
  "a changing push replaces the DOM even though the reader is selecting"),
 "test_transcript_stable.py", "red",
 "the owner's bug, second attempt: the selection is destroyed mid-stream because innerHTML is "
 "replaced ~20x/s while a reply streams. The v1.2.91 guard looks like it covers this and does "
 "not - it only skips pushes whose html is byte-identical, and a streaming push never is. Caught "
 "by pushing DIFFERENT html under a live selection and requiring the selection text to survive"),
 ("c186_flush_ignores_live_selection", ("web_ui.html",
  '  if (pendingHtml === null || readingSelected()) return;',
  '  if (pendingHtml === null) return;   // CONTROL',
  "the held frame paints while the selection is still live"),
 "test_transcript_stable.py", "red",
 "the release handler fires on every selectionchange document-wide, including ones unrelated to "
 "the transcript, so it must re-check before painting. Drop the re-check and the very next "
 "unrelated selectionchange destroys the selection the hold exists to protect - the fix "
 "half-works and then breaks itself"),
 ("c187_hold_not_scoped_to_transcript", ("web_ui.html",
  '  return !!(a && f && tr.contains(a) && tr.contains(f));',
  '  return !!(a && f);   // CONTROL',
  "any document selection freezes the transcript, not just one inside it"),
 "test_transcript_stable.py", "red",
 "without the containment test, selecting text in the SIDEBAR or the composer stalls the chat "
 "pane - a freeze triggered from somewhere the reader has no idea is connected to it. Both ends "
 "are checked, not one, because a range from the chat into the composer would otherwise qualify. "
 "Measured that focusing the composer collapses the document selection, so the normal select-then-"
 "reply flow cannot wedge the pane shut and leave Send painting nothing"),

 # ── v1.2.94 (same turn): the ~1-in-8 flake in test_live_render.py's "following is ON
 # by default" was a real bug, not a timing artifact. Found while chasing my own gate
 # failure - and NOT caused by my change (the known-good 1.2.93 file flaked 1/8 too).
 ("c188_stale_scroll_turns_follow_off", ("web_ui.html",
  '      if (!tail.isConnected) return;\n',
  '',
  "a scroll event from a detached tail is treated as a user drag"),
 "test_live_render.py", "red",
 "scroll events are dispatched at the NEXT rendering opportunity, so one can arrive after "
 "liveAttach()'s setTimeout(0) cleared its programmatic guard AND after a panel repaint replaced "
 "the element the handler closed over. A detached node reports scrollTop 0 while panelLiveScroll "
 "holds the NEW node's large value, so `up` reads true and following switches itself off with no "
 "user gesture - long output silently stops auto-scrolling. Removing the guard reproduces the exact "
 "flake signature deterministically AND trips the pre-existing check, which is what proves the two "
 "were the same bug rather than a coincidence of timing"),

 # ── v1.2.95: the v1.2.94 hold could strand the PREVIOUS chat's transcript on screen.
 # Found by asking "does the current behaviour cause any issue?" rather than by a report -
 # the owner never hit it, but it is wrong content, not a glitch.
 ("c189_stale_chat_stranded", ("web_ui.html",
  '  if (renderChrome._chat !== S.current) {\n',
  '  if (false) {   // CONTROL\n',
  "switching chats never drops the stale highlight, so the hold keeps the old chat painted"),
 "test_transcript_stable.py", "red",
 "the sidebar's chatrow mousedown calls preventDefault() to stop a drag-start selecting text, "
 "which PRESERVES the document selection across the click - so selecting in chat A then clicking "
 "chat B reached setTranscript() with readingSelected() true and HELD chat B's html behind chat A's "
 "highlight. The row shows B selected while the pane still shows A. Caught by driving the payload "
 "shape _push_view really sends (html AND chrome together): the first probe hand-fed html with no "
 "chrome, renderChrome never ran, and the guard under test was unreachable - identical output "
 "before and after, which is not evidence"),

 # ── v1.2.96: the web build's only route back to hidden chat history ─────────
 # The bug this fix replaces was invisible by construction: tk.Button raised on a
 # TranscriptBuffer and a bare except swallowed it, so nothing failed loudly - the control
 # simply was not there. These re-create each way that outcome can come back.
 ("c190_earlier_control_swallowed", ("deskpilot.py",
  "            # Non-Tk sink (web shell): emit the control as a tagged line instead.",
  "            return   # CONTROL: swallow the fallback, back to the pre-fix no-op",
  "the non-Tk fallback is skipped, so the control silently does not exist"),
 "test_earlier_messages.py", "red",
 "THE ORIGINAL BUG, restored one level down. Deleting the fallback body is the obvious break "
 "and not the interesting one - the interesting one keeps the code present and lets the outer "
 "except eat it, which is exactly how this shipped unnoticed: no traceback, no error, just "
 "chat history past the render window with no way to view it. A swallow inside a render path "
 "is indistinguishable from success unless something counts what actually came out"),
 ("c191_earlier_tag_never_bound", ("deskpilot.py",
  '                self.chat_text.tag_bind(self.EARLIER_TAG, "<Button-1>",',
  '                self.chat_text.tag_bind("load_earlier_typo", "<Button-1>",',
  "the line is emitted with a tag that has no click handler"),
 "test_earlier_messages.py", "red",
 "The realistic coding error, and the one a presence check cannot see. The line still renders "
 "and still reads correctly - Load earlier messages is on screen - so every text assertion "
 "stays green. But the renderer only adds data-hook to a tag that actually carries a Button-1 "
 "binding, so the control becomes inert text: worse than absent, because it now looks like a "
 "fix. The inserted tag and the bound tag must be the SAME tag, which is why the suite asserts "
 "that identity directly instead of checking both halves separately"),
 ("c192_earlier_control_unstyled", ("web_ui.html",
  ".transcript .note.clickable{\n"
  "  cursor:pointer; color:var(--dim); background:var(--surface2);",
  ".transcript .note.clickable{\n"
  "  color:var(--dim); background:var(--surface2);",
  "the control loses its pointer cursor and reads as plain text"),
 "test_earlier_messages.py", "red",
 "The colour and affordance cannot come from tag_configure: stylesheet() ships only the boot "
 "tag table and this tag is minted per render, so a Tk-side foreground never reaches the page "
 "- the same trap that left every drawer colourless before _refresh_styles. Asserted on "
 "COMPUTED STYLE in a real browser, because the DOM would happily report a correctly classed "
 "element that paints as an unstyled grey line nobody clicks"),

 # ── v1.2.96: the Live tab must look alive for PYTHON children too ────────
 # Section 10 of test_live_tab.py uses `cmd /c echo`, which flushes per command, so it stays
 # green with or without this control. Only the unflushed-Python-child check can see the
 # difference - which is the whole point: the owner's screenshot showed "0 captured" on a
 # running command, and the cause was pipe buffering, not the panel.
 ("c193_child_env_dropped", ("deskpilot.py",
  "                                env=_child_env(),\r\n"
  "                                cwd=cwd or tempfile.gettempdir())",
  "                                cwd=cwd or tempfile.gettempdir())",
  "Python children block-buffer stdout on a pipe, so the Live tab shows nothing until exit"),
 "test_live_tab.py", "red",
 "Removing env= is a one-character-class edit that breaks nothing testable by running a "
 "command and checking its output - the command still succeeds, stdout is still complete, "
 "and every other suite stays green. What changes is only WHEN the bytes arrive, which is "
 "the entire feature. This is the control that proves the streaming check measures timing "
 "rather than correctness: if it comes back green, the check is not actually watching the "
 "pipe and the tab can regress to looking dead with no test noticing"),

 # c194/c195: the two halves of the Live cap fix, which HIDE each other. Trimming the front is
 # only safe because the cursor went absolute at the same time; either half alone is a bug, and
 # section 4's delta tests cannot see either because they never reach the cap (base stays 0, so
 # blob-relative and absolute are the same number). A control per half, not one combined.
 ("c194_live_cap_keeps_oldest", ("deskpilot.py",
  "    def publish(self, data: bytes) -> None:\r\n"
  "        # Keep the NEWEST LIVE_TAIL_CAP bytes. The first version filled the buffer and then\r\n"
  "        # discarded everything after it, so a long-running command's Live card showed its\r\n"
  "        # startup noise forever and the line that actually mattered - the error at the end -\r\n"
  "        # was the part thrown away. Same direction-of-trim bug as _BgJob._drain, found by\r\n"
  "        # fetching a capped run's output and reading its first and last lines.\r\n"
  "        with self.lock:\r\n"
  "            self.chunks.append(data)\r\n"
  "            self.bytes += len(data)\r\n"
  "            if self.bytes > LIVE_TAIL_CAP:\r\n"
  "                over = self.bytes - LIVE_TAIL_CAP\r\n"
  "                self.dropped += over\r\n"
  "                self.bytes -= over\r\n"
  "                self.base += over\r\n"
  "                out: List[bytes] = []\r\n"
  "                skip = over\r\n"
  "                for c in self.chunks:\r\n"
  "                    if skip <= 0:\r\n"
  "                        out.append(c)\r\n"
  "                        continue\r\n"
  "                    if len(c) <= skip:\r\n"
  "                        skip -= len(c)\r\n"
  "                        continue\r\n"
  "                    out.append(c[skip:])\r\n"
  "                    skip = 0\r\n"
  "                self.chunks = out\r\n",

  "    def publish(self, data: bytes) -> None:\r\n"
  "        with self.lock:\r\n"
  "            room = LIVE_TAIL_CAP - self.bytes\r\n"
  "            if room <= 0:\r\n"
  "                self.dropped += len(data)\r\n"
  "                return\r\n"
  "            if len(data) > room:\r\n"
  "                self.chunks.append(data[:room])\r\n"
  "                self.dropped += len(data) - room\r\n"
  "                self.bytes = LIVE_TAIL_CAP\r\n"
  "            else:\r\n"
  "                self.chunks.append(data)\r\n"
  "                self.bytes += len(data)\r\n",
  "Live cap kept the OLDEST bytes, so the card shows startup noise forever"),
 "test_live_tab.py", "red",
 "The shipped bug: fill the buffer, then discard everything after it. The card keeps reporting a "
 "full 256 KB and 'output was capped', so every size and note assertion stays green - only the "
 "CONTENT is wrong, and it is wrong in the direction that hides the failure (the head you keep "
 "looks like plausible output). A suite that checks 'was it capped' without checking 'which end "
 "survived' cannot fail here, which is how it shipped"),

 ("c195_live_cursor_blob_relative", ("deskpilot.py",
  "        with self.lock:\r\n            return self.base + self.bytes",
  "        with self.lock:\r\n            return self.bytes",
  "Live cursor became blob-relative, so a stale cursor skips bytes"),
 "test_live_tab.py", "red",
 "The bug the fix would have introduced on its own. Make the cursor blob-relative while the trim "
 "keeps the newest bytes and NOTHING in the pre-existing suite notices: base is 0 until the cap "
 "first bites, so every delta test passes, and the failure only appears on the fetch AFTER a run "
 "crosses 256 KB - where the page's stale cursor silently skips `base` bytes and the card jumps, "
 "losing output. Losing output is worse than the truncation the trim was added to fix, so this "
 "control is the one that matters most of the batch"),

 ("c196_subagent_temp_falsy_zero", ("deskpilot.py",
  '                  "temperature": (float(TEMP_DEFAULT) if child_temp is None\r\n'
  '                                  else child_temp),',
  '                  "temperature": child_temp or 0.7,',
  "Subagent temperature fell back with `or`, so 0.0 became 0.7"),
 "test_subagents_b8.py", "red",
 "The shipped fix's own defect, and the reason a getsource() grep is not a test. `or` treats 0.0 "
 "as absent; chat_temperature() always returns a float and TEMP_VALUES starts at 0.0, so a chat "
 "deliberately set to 0.0 - the setting for a deterministic child - silently ran its subagents at "
 "0.7, which is the same override the fix was written to remove. Invisible to every existing check "
 "in the suite because they inspect source text, not the kwargs the child was called with"),

 ("c197_no_overflow_wrap", ("web_ui.html",
  "  overflow-wrap:break-word;\n",
  "",
  "The pane lost overflow-wrap, so a long URL overflows the bubble again"),
 "test_long_url_c22.py", "red",
 "A URL has no space, therefore no soft-wrap opportunity, so an over-long one cannot break "
 "and cannot fit: it painted straight past the right border of the user bubble (owner "
 "screenshot). Nothing in the stylesheet had overflow-wrap at all. Deleting the one "
 "declaration is a single-line edit that breaks no test which only checks the DOM or the "
 "text content - the message is still there, still one node, still the same string - so "
 "only a suite measuring PAINTED boxes can catch it. That is why this suite exists, and why "
 "the control targets the declaration rather than the markup"),

 ("c198_bubble_padding_between_lines", ("web_ui.html",
  "margin-top:0; border-top:0; padding-top:0;",
  "margin-top:0; border-top:0;",
  "Bubble blocks regained top padding, so pasted lines are double-spaced again"),
 "test_chat_bubbles.py", "red",
 "The renderer emits one .body block per source line and `.turn.user > *` gave every block "
 "5.46px top AND bottom padding, so each interior line boundary cost ~11px of pure space - a "
 "6-line terminal paste read as double-spaced (owner 2026-11-15). Nothing was inserted on the "
 "send path: the stored text was read first and has single newlines with no trailing "
 "whitespace. Only a suite measuring PAINTED padding per block can catch this, because the "
 "text content, the DOM shape and the block count are all identical either way."),

 # ── chat links (v1.2.102) ──────────────────────────────────────────────────────
 # The link path has four independent layers - renderer, page selector, page bridge
 # call, app-side scheme guard - and each can fail alone. A control per layer, each
 # changing exactly one of them.
 ("c199_link_href_never_derived", ("transcript_html.py",
  "    return m.group(1) if m else None",
  "    return None",
  "The renderer stopped deriving an href, so links are inert text again"),
 "test_chat_links.py", "red",
 "The original defect: `hrefs = getattr(buf, \"_hrefs\", {})` read a registry the buffer never "
 "populated, so href was always None and no <a> was ever emitted - the URL rendered as plain text "
 "and nothing was clickable. Forcing the derivation to None reproduces exactly that, and the suite "
 "must go red on the FIRST assertion (an <a> is emitted), not on something downstream."),

 ("c200_link_click_reaches_nothing", ("web_ui.html",
  '  call("open_url", href);',
  "  void href;",
  "The click handler no longer reaches the bridge"),
 "test_chat_links.py", "red",
 "An anchor that renders correctly but forwards to nothing is the half-fixed version of the same "
 "bug, and it is the one a DOM-only test would wave through. The suite asserts window.__calls "
 "actually recorded open_url with the exact URL, so this goes red on the click, not the markup."),

 ("c201_link_selector_grabs_images", ("web_ui.html",
  'const a = e.target.closest("a[data-link]");',
  'const a = e.target.closest("[data-link]");',
  "The link selector dropped the element type and now matches <img> too"),
 "test_chat_links.py", "red",
 "The renderer puts data-link=1 on image thumbnails as well (pinned by the C15 zoom test), so a "
 "selector that matches any [data-link] steals the click from the lightbox and sends an image's "
 "src to the browser. This is the trap the comment warns about; the suite clicks an "
 "<img data-link> and asserts open_url was NOT called."),

 ("c202_scheme_guard_wide_open", ("deskpilot.py",
  'OPENABLE_URL_RE = re.compile(r"^https?://[^\\s<>\\"\'()\\[\\]{}\\x00-\\x1f]+$", re.I)',
  'OPENABLE_URL_RE = re.compile(r"^.*$", re.I)',
  "The OS-opener scheme allowlist accepts anything"),
 "test_chat_links.py", "red",
 "The guard that actually matters, because it sits at the one call that reaches the OS. Loosening "
 "it is invisible to every other check - the renderer and the page still refuse non-http(s), so "
 "only the direct _open_url assertions see it. That is precisely why the guard is duplicated down "
 "there rather than trusted from upstream: a future change to an upstream layer must not silently "
 "widen what the OS will open."),

 # ⚠ The ANCHOR here is the live percentage, and that number is the owner's preference: it has been
 # min(78%,64ch) -> 92% -> 67% across two days. If it is nudged again this anchor must move with it
 # or break_it silently cannot apply and the gate reports a problem rather than a red test.
 ("c203_bubble_width_back_to_ch", ("web_ui.html",
  "max-width:67%}",
  "max-width:min(78%, 64ch)}",
  "The user bubble went back to a font-relative cap"),
 "test_chat_links.py", "red",
 "Not a link control - it pins the width change that shipped with it (owner 2026-11-16: \"is there "
 "a reason why the width can't be wider?\"). The ch term was what actually bound, so a wide window "
 "still produced a ~430px bubble. The suite asserts the computed max-width is a percentage AND that "
 "the painted bubble beats that measured 430px, so reverting the unit or shrinking the pane both "
 "fail. ⚠ The ANCHOR is the live percentage and has already had to move once (92% -> 67%)."),

 # ⚠ Same anchor coupling as c203: this anchor contains BOTH the fit-content declaration and the live
 # 67%. Change either without moving this string, break_it cannot apply, and the gate reports a
 # problem rather than a red test.
 ("c204_bubble_never_shrinks", ("web_ui.html",
  ".transcript .turn.user{width:fit-content; margin:0 0 calc(var(--cfs) * 0.62) auto; max-width:67%}",
  ".transcript .turn.user{margin:0 0 calc(var(--cfs) * 0.62) auto; max-width:67%}",
  "The user bubble stopped shrink-wrapping and fills its column again"),
 "test_chat_bubbles.py", "red",
 "A block box fills its containing block whatever the content, so without width:fit-content a "
 "two-word message measured the SAME 567px as a 400-word one - the owner's complaint ('all messages "
 "are in a big bubble') was exact, and no amount of max-width tuning fixes it because the cap was "
 "never the problem. Removing fit-content reproduces that. The suite asserts a CURVE (small when "
 "short, monotonic growth, right edge pinned, left inset shrinking, wraps past the cap), so this "
 "must fail on the small-bubble point while the cap checks still pass - which is what proves the "
 "curve does real work rather than restating the stylesheet."),

 # Flips the flag rather than deleting it: removing `thinking_off_ok` entirely would make the
 # summary path raise NameError, which is red for the WRONG reason (a crash, not a behaviour).
 # Setting it False keeps the code valid and reproduces the actual shipped defect.
 #
 # ⚠ ANCHORS HERE ARE \r\n ON PURPOSE. deskpilot.py is CRLF and break_it reads it with
 # read_bytes().decode() - NO newline translation - so a "\n" anchor matches 0 and the control
 # aborts as "not isolated". Verifying an anchor with Path.read_text() gives a FALSE count of 1,
 # because that call translates CRLF to LF. Either use \r\n or keep the anchor single-line.
 ("c205_summary_thinking_left_on", ("deskpilot.py",
  "        thinking_off_ok = True\r\n        while client is not None:",
  "        thinking_off_ok = False\r\n        while client is not None:",
  "The compaction summary stopped asking for thinking to be turned off"),
 "test_summary_thinking_off.py", "red",
 "The defect the owner reported live: 'Compaction summary was empty - retrying with a larger "
 "completion budget (16384)'. Neither summary path sent a reasoning control, so the request went "
 "out at the SERVER DEFAULT effort, and a reasoning model can charge its whole completion budget "
 "to hidden thinking and return content=''. The ladder then treats the symptom - 4096 -> 16384 -> "
 "uncapped only buys the thinking more room. The suite asserts the SENT kwargs carry "
 "enable_thinking False and that exactly ONE request was needed, so this fails on the request "
 "itself, not on a downstream fallback."),

 ("c206_handoff_thinking_left_on", ("deskpilot.py",
  "        thinking_off_ok = True\r\n        while True:",
  "        thinking_off_ok = False\r\n        while True:",
  "The handoff summary stopped asking for thinking to be turned off"),
 "test_summary_thinking_off.py", "red",
 "Same defect, second path. Handoff is the worse of the two because it runs precisely when the "
 "window has already overflowed, so a wasted attempt costs the user the whole turn rather than a "
 "note that scrolls past. Pinned separately because the two loops are independent code and either "
 "could regress alone - which is exactly how both came to be missing the control in the first "
 "place, after the title request had already been fixed for it."),

 # ── model residency + why a model list came back empty (2026-11-18) ───────
 # The owner's ai-server board died and a temporary box took over. DeskPilot web
 # could not use it while the old build could, and OpenRouter behaved the same way.
 # The connection code is byte-identical between the two builds (measured), so this
 # was never a web-vs-Tk difference - it was the app being unable to see a loaded
 # model, and being unable to say why. Four layers, each breakable alone.
 ("c207_strata_residency_clause_off", ("deskpilot.py",
  "            in CTX_PRESENCE_IS_LOADED_OWNERS:",
  "            in ():",
  "The presence-is-residency clause no longer matches any dialect"),
 "test_model_residency.py", "red",
 "The measured defect. The live server at 10.0.4.96:47832 answers /models with exactly one entry "
 "and NO residency field anywhere: {\"id\":\"iq3_s\",\"owned_by\":\"strata\",\"meta\":{...}}. "
 "loaded_model_ids() returned [] for it, so the app reported 'no model loaded' on a server that "
 "was answering fine, and the 404 model_not_found self-heal - which only substitutes a name when "
 "it can see exactly ONE loaded model - stopped being able to repair a stale Model Name after the "
 "server swap. Disabling the clause reproduces that exactly."),

 ("c208_residency_trusts_absence", ("deskpilot.py",
  '    if entry.get("max_model_len") and entry.get("id"):',
  '    if entry.get("id"):',
  "Presence is now treated as residency for EVERY dialect"),
 "test_model_residency.py", "red",
 "The dangerous direction of the same fix, and the one a careless patch introduces. Reading 'no "
 "residency flag' as 'loaded' is wrong for LM Studio and Ollama, which list every INSTALLED model "
 "rather than only the resident one - the app would then claim a model is resident when it is not, "
 "turning a clear error into a silent wrong answer. The suite pins the negatives (Ollama catalogue "
 "entry, plain OpenAI entry, explicit not_loaded) precisely so this cannot be waved through as a "
 "simplification of the dialect table."),

 ("c209_model_list_failure_silent", ("deskpilot.py",
  '        errors["reason"] = _conn_failure_words(e)',
  "        pass",
  "A failed model-list read stopped reporting its cause"),
 "test_model_residency.py", "red",
 "The half that made the report undiagnosable. fetch_model_info returned [] for a wrong URL, a dead "
 "server, a rejected key and a server with no /models - all four indistinguishable, so a user "
 "staring at an empty model list had no way to know which to fix, and neither did the log. The "
 "suite drives real failures (refused port, unresolvable host, HTTP 401/404/429, non-JSON 200) and "
 "asserts each names its cause, so this fails on the reporting contract rather than on a string."),

 ("c210_banner_hides_ids_it_has", ("deskpilot.py",
  'and m.get("id")]\r\n    if ids:',
  'and m.get("id")]\r\n    if False:',
  "The model_not_found banner stopped showing the ids it was holding"),
 "test_model_residency.py", "red",
 "The OpenRouter dead end, measured: that server lists 480 models and reports none as loaded, "
 "because it routes to models it does not host. The old banner said '(none reported loaded)' and "
 "told the user to use one of those exact ids - pointing at a list that was empty on screen while "
 "the app was holding 480 valid ones, and normalize_model_name resolves nothing on a proxy, so the "
 "typed name had to be exact. The suite asserts the ids appear in the message, so suppressing the "
 "branch reproduces the dead end."),

 ("c211_batch_variants_kept", ("deskpilot.py",
  '        eps = m.get("endpoints")',
  '        eps = None',
  "The chat-endpoint filter stopped dropping batch-only catalog variants"),
 "test_model_residency.py", "red",
 "Measured on the live catalogue: 106 of 480 entries are catalog variants, and a ':batch' entry's "
 "ONLY endpoint is /api/v1/batches - it cannot serve a chat completion, yet it sits in the same "
 "list as the real model and reads like a spelling of it. Picking one is a guaranteed failure at "
 "chat time. Absence of the field must still mean UNKNOWN (local servers send none), which the "
 "suite pins separately, so this control cannot be satisfied by simply inverting the test."),

 ("c212_nonchat_models_kept", ("deskpilot.py",
  '        mods = arch.get("output_modalities")',
  "        mods = None",
  "The output-modality filter stopped dropping non-chat models"),
 "test_model_residency.py", "red",
 "The catalogue mixes in image generators and embedding models that can never answer a chat "
 "completion. They are the entries a user is most likely to pick by accident, because the picker "
 "shows names, and a name like 'Gemini 4 Neon' with an image variant beside it looks usable."),

 ("c213_unknown_tools_as_unsupported", ("deskpilot.py",
  '        known = isinstance(params, list)',
  "        known = True",
  "Missing tool metadata is now read as 'does not support tools'"),
 "test_model_residency.py", "red",
 "The same over-trust error as c208, on the other field. A local server (Strata, Unsloth, Ollama) "
 "sends no supported_parameters at all, so treating absence as a negative flags every good local "
 "model 'no tools' and sorts it to the bottom of the browser as if it were unusable. The suite "
 "pins the local entry explicitly: tools_known False, kept, not flagged."),

 ("c214_pasted_url_not_stripped", ("deskpilot.py",
  '    if "://" in cand or cand.lower().startswith(("openrouter.ai", "www.openrouter.ai")):',
  '    if False:',
  "A pasted model URL stopped being reduced to its id"),
 "test_model_residency.py", "red",
 "Measured against the live catalogue: 7 of 10 realistic pastes used to fail SILENTLY - the value "
 "saved fine and then 404'd at chat time, which is the worst failure shape because nothing tells "
 "the user until a turn dies. The owner browses openrouter.ai and picks a model there, so a URL "
 "or a display name is what actually gets pasted, not the id. Disabling the URL branch reproduces "
 "that dead end."),

 ("c215_routing_drops_comma_list", ("deskpilot.py",
  '            if last_list_key and out.get(last_list_key):',
  '            if False:',
  "A comma-separated provider list silently kept only its first entry"),
 "test_model_residency.py", "red",
 "The documented form is 'order=deepseek,fireworks'. Splitting on commas turns the second provider "
 "into a bare token, and dropping it sends a routing preference that is NOT what the user typed - "
 "measured: it did exactly that before the fix. Silent, and it changes which provider bills them."),

 ("c216_price_shown_as_zero", ("deskpilot.py",
  '    if f <= 0:\r\n        return ""',
  '    if f <= 0:\r\n        return "$0.00"',
  "A missing price rendered as $0.00 instead of nothing"),
 "test_model_residency.py", "red",
 "The one wrong answer that costs real money: a server that publishes no pricing (every local one) "
 "would show '$0.00', which reads as free. Absence must render as nothing, so the user knows the "
 "figure is unknown rather than zero."),

 ("c217_profile_apply_leaks_other_keys", ("deskpilot.py",
  '            return {k: row[k] for k in PROFILE_KEYS if row.get(k) not in (None, "")}',
  '            return {k: row[k] for k in PROFILE_KEYS if row.get(k) not in (None, "")} | {"model_name": ""}',
  "A profile apply blanked a field the profile does not set"),
 "test_model_residency.py", "red",
 "The property under test is that apply returns ONLY the keys the profile carries, so a profile with "
 "no model cannot wipe the model the user already typed. This control was vacuous twice before "
 "being measured: it first targeted next/settings_window.py, which the browser suite cannot see "
 "because that suite stubs the bridge, then targeted a line that does not exist in deskpilot.py at "
 "all (the pure helper has no `self`). It now breaks an assertion the suite really makes."),

 ("c218_profile_save_duplicates", ("deskpilot.py",
  '    rows = [r for r in _profiles(settings) if r["name"].lower() != name.lower()]',
  '    rows = _profiles(settings)',
  "Saving the same profile name appended a duplicate instead of replacing"),
 "test_model_residency.py", "red",
 "A dropdown with two entries of the same name cannot show which one is current, and the one "
 "applied depends on list order - so the user's edits appear to be ignored. Replacing by name is "
 "what makes Save idempotent."),

 ("c219_snippet_parse_blanks_fields", ("deskpilot.py",
  '                out[dst] = v.strip()\r\n            prov = blob.get("provider")',
  '                out[dst] = ""\r\n            prov = blob.get("provider")',
  "A partial paste blanked fields it did not mention"),
 "test_model_residency.py", "red",
 "The parser must return only the keys it FOUND. Writing empty strings for absent ones would "
 "wipe a URL or key the user had already typed just because their paste only carried a model name."),

 ("c220_openrouter_reasoning_dropped", ("deskpilot.py",
  '           or getattr(obj, "reasoning", None)\r\n           or extra.get("reasoning_content")',
  '           or None\r\n           or extra.get("reasoning_content")',
  "The reasoning reader stopped accepting OpenRouter's `reasoning` field"),
 "test_model_residency.py", "red",
 "The owner's report: 'I can't see the thinking text when connected to open router'. Measured: "
 "both the streaming loop and the non-streaming path read ONLY reasoning_content, while OpenRouter "
 "sends `reasoning`. The thinking was arriving on the wire and being dropped with no error, so "
 "nothing anywhere said it was missing. Removing the second branch reproduces that exactly."),

 ("c221_router_given_template_dialect", ("deskpilot.py",
  '    if is_router_url(server_url):\r\n        if val == "off":',
  '    if False:\r\n        if val == "off":',
  "A router was sent the local chat-template dialect instead of `reasoning`"),
 "test_model_residency.py", "red",
 "Measured with a local stub server capturing the real request body: on an OpenRouter URL the app "
 "sent ONLY chat_template_kwargs, `reasoning` was null, and the owner's 'High' never reached them - "
 "the thinking control was inert on a router while looking perfectly functional in the UI. "
 "Disabling the router branch reproduces that silent no-op."),

 ("c222_ladder_misses_reasoning_refusal", ("deskpilot.py",
  'THINKING_REFUSAL_HINTS = ("enable_thinking", "chat_template_kwargs",\r\n                          "reasoning_effort", "reasoning effort", "reasoning")',
  'THINKING_REFUSAL_HINTS = ("enable_thinking", "chat_template_kwargs",\r\n                          "reasoning_effort", "reasoning effort")',
  "A rejection naming `reasoning` no longer triggers the drop-and-retry"),
 "test_model_residency.py", "red",
 "The retry ladder used to be an inline any(...) inside the streaming loop, which no unit suite "
 "can drive - so this control stayed green while proving nothing (the gate caught it). The ladder "
 "is now the named predicate is_thinking_refusal(), which the suite tests directly, so removing the "
 "router spelling is observable. Without it, a server refusing the router's `reasoning` object "
 "fails the whole turn instead of retrying without it."),

 ("c223_auth_predicate_overfires", ("deskpilot.py",
  '    for code in ("401", "403"):',
  '    for code in ("40", "41"):',
  "The auth predicate matched status-code fragments anywhere in the text"),
 "test_model_residency.py", "red",
 "Measured: matching bare '401'/'403' as substrings fired on 'context length exceeded: "
 "140318 tokens' and 'exit 403', so every context-overflow error would have been reported as "
 "an API-key problem - a confident, wrong instruction on a different bug. The suite pins both "
 "directions (real 401s match, token counts do not), so loosening the match is visible."),

 ("c224_profile_saved_to_wrong_file", ("next/settings_window.py",
  '            ok = bool(self._persist())\n        return {"ok": ok, "message": ("Saved profile',
  '            ok = bool(app.save_settings(self._settings))\n        return {"ok": ok, "message": ("Saved profile',
  "A saved profile was written to the child's default settings file, not the store"),
 "test_profile_persistence.py", "red",
 "The exact bug the owner hit twice: profile_save called app.save_settings() DIRECTLY, and "
 "save_settings() writes the module-global SETTINGS_FILE - in the settings CHILD process the "
 "default path, not the store the parent handed it. The profile landed in the wrong file, the "
 "dropdown showed it from memory, and the next open found nothing. The suite forces the module "
 "default away from the store so this is catchable; without that first assertion every other "
 "check in it would pass on the broken code."),

 ("c225_failed_fetch_cached_as_empty", ("next/settings_ui.html",
  '    if (rows === null) {\n      setTimeout(() => { if (!state.profiles) render(); }, 300);\n      state.profiles = null;',
  '    if (rows === null) {\n      state.profiles = [];\n      return;',
  "A failed profile fetch was cached as [] (truthy in JS) and never retried"),
 "test_profiles_at_open.py", "red",
 "The reported bug, reproduced exactly: the page rendered before pywebview injected its bridge, "
 "the fetch threw, and the catch stored [] as if it were a loaded list. Because [] is TRUTHY in "
 "JS, the guard `if (!state.profiles)` never retried, so both dropdowns stayed empty for the whole "
 "session and only filled in after a save. The suite boots with the bridge ABSENT and injects it "
 "late, exactly as pywebview does. NOTE: an earlier version of this control only removed the "
 "'Loading…' branch and stayed GREEN - the boot-order fix alone still let the fetch succeed, so "
 "the mutation has to reintroduce the caching to be a real control."),

 ("c226_router_sampler_warning_silent", ("deskpilot.py",
  '        if tk not in (None, "") and int(float(tk)) > 0:',
  '        if False:',
  "A restrictive top_k on a router stopped being flagged"),
 "test_model_residency.py", "red",
 "Measured on the owner's own profile: it carried `top_k: 20` from a local llama.cpp "
 "server, and the same model on a router produced a wall of mixed-script garbage on a "
 "second PC. OpenRouter supports top_k, so nothing is wrong with sending it - the problem "
 "is that it travels silently when the user switches servers. The suite pins that the "
 "warning fires for top_k=20 AND stays silent for 0/blank/junk, so silencing it is visible."),

 ("c227_claude_max_tokens_omitted", ("deskpilot.py",
  '    if is_anthropic_url(url):\r\n        return max(8192, mt)',
  '    if is_anthropic_url(url):\r\n        return None',
  "Claude stopped being sent the max_tokens its API requires"),
 "test_model_residency.py", "red",
 "Measured on the real request body: with max_tokens=0 (DeskPilot's 'server default') the "
 "key was ABSENT, and Anthropic requires it on every request - so a default-configured "
 "Claude connection could not complete a single turn. The decision now lives in the named "
 "predicate chat_max_tokens(); while it was inline in the worker loop this control stayed "
 "GREEN, because no suite can drive that loop. Extracting it is what made the control real."),

 ("c228_anthropic_guard_substring", ("deskpilot.py",
  '    return host == "api.anthropic.com" or host.endswith(".anthropic.com")',
  '    return "anthropic" in u',
  "The Claude guard went back to a loose substring match on the whole URL"),
 "test_model_residency.py", "red",
 "Measured: a naive substring check classified https://evil.example.com/api.anthropic.com/v1 "
 "as Anthropic, which hands a third-party host the Claude request shape and the Claude token "
 "budget. The suite pins four lookalike shapes (in path, in query, as a prefix, and a real "
 "subdomain) so a loose match cannot pass."),

 ("c229_update_creates_duplicate", ("next/settings_ui.html",
  '      const name = typed || (editing ? editing.name : "");',
  '      const name = typed;',
  "Updating a loaded profile stopped falling back to its name, so it duplicated"),
 "test_profile_edit_ui.py", "red",
 "The reported gap: with the name box emptied or altered, Save used only what was typed, so "
 "updating a loaded profile created a SECOND one with the same-looking title instead of "
 "replacing it. A profile list with two rows that look identical cannot be trusted, which is "
 "why the backend upsert alone was not enough - the UI has to know which profile it is "
 "editing. The suite asserts the count does not grow and the store row actually changes."),

 ("c230_phantom_tool_prompts", ("deskpilot.py",
  '        if not self._tool_exists(name):\r\n            return f"ERROR: Unknown tool',
  '        if False:\r\n            return f"ERROR: Unknown tool',
  "A tool that does not exist reached the permission prompt again"),
 "test_model_residency.py", "red",
 "Reported: a dialog asked to allow `write_file_test`, a name that is not a tool - it came from "
 "a malformed call. Two harms: a dialog that cannot accomplish anything steals attention, and "
 "'Always allow' would PERSIST a permission for a phantom that no chip can show or clear. The "
 "dispatch already refused unknown names, but only AFTER the dialog. The guard now runs before "
 "any prompt; this control removes it and the suite's phantom-name assertions fail."),

("c231_plan_wall_only_in_the_loop", ("deskpilot.py",
  '        if plan_tool_blocked(self._plan_chat(), name):\r\n'
  '            return (f"ERROR: Tool',
  '        if False:\r\n'
  '            return (f"ERROR: Tool',
  "a write ran in plan mode because the executor does not refuse"),
 "test_plan_mode_b7.py", "red",
 "Reported by the owner: in plan mode write_local_file CREATED files while edit_local_file "
 "and run_shell were refused. The allow-list and plan_tool_blocked() were both correct, and "
 "the gate in the dispatch loop was correct too - which is why the code reviewed clean and the "
 "behaviour was still wrong. The wall existed at ONE call site. _execute_tool() is the choke "
 "point every tool call passes through, and a subagent path calls it directly. The suite now "
 "calls the real executor and asserts the file never lands; removing the guard makes it land."),

("c232_stale_pending_plan_rearms", ("deskpilot.py",
  '        self._pending_project = None\r\n        self._pending_plan = None',
  '        self._pending_project = None',
  "a new chat was born in plan mode after the user turned it off"),
 "test_plan_mode_b7.py", "red",
 "The owner reported the Plan toggle re-engaging on its own ~8 times. _apply_plan_mode parks "
 "the value in _pending_plan when no chat is open, and load_chat() cleared every other pending "
 "value but not that one, while new_chat() applies _pending_plan unconditionally. One "
 "welcome-screen click therefore armed plan mode for every later chat. This is also the true "
 "explanation of the write that 'should' have been refused: that chat was not in plan mode at "
 "all. The mutation drops only the _pending_plan clear, leaving the rest of the list intact."),

("c233_gate_and_checkbox_two_resolvers", ("deskpilot.py",
  '        if self._busy:\r\n            run = self._plan_chat()\r\n'
  '            if run is not None:\r\n                return run\r\n',
  '',
  "the Plan checkbox read a different chat than the gate, so a click inverted plan mode"),
 "test_plan_mode_b7.py", "red",
 "The reported 'plan mode switches itself on, ~10 times a session' was NOT a sticky flag "
 "(the live store held zero chats with plan true) and NOT the allow-list. Two resolvers: the "
 "gate reads _plan_chat() keyed on _run_chat_id, the checkbox and toggle read "
 "_plan_chat_view() keyed on current_chat_id. With a turn running in chat A while the user "
 "looks at chat B, A was gated and the box showed OFF; clicking it computed not "
 "chat_plan(B)=True and wrote it to B, so the click meant to unblock the model SET plan mode "
 "on a chat that was not blocking, and every later press toggled the wrong record. Removing "
 "the busy-preference makes the two resolvers disagree again and section 18 goes red."),

("c234_firecrawl_back_on_v1", ("deskpilot.py",
  '"https://api.firecrawl.dev/v2/scrape"',
  '"https://api.firecrawl.dev/v1/scrape"',
  "the scraper posted to the retired v1 endpoint"),
 "test_firecrawl_v2.py", "red",
 "Firecrawl emailed that v1 shuts down 2026-12-10 15:00 UTC and every /v1 request "
 "afterwards returns HTTP 410. DeskPilot posts to one endpoint, so this is the whole "
 "exposure - and it is a dated break: the code works perfectly until that timestamp "
 "and fails for every user after it, with no code change in between. The suite asserts "
 "the OUTBOUND url captured from a stubbed transport, so it cannot be satisfied by a "
 "comment or docstring mentioning v2; putting the URL back makes the endpoint checks fail."),

("c235_stream_retry_misses_provider_5xx", ("deskpilot.py",
  '        if code is not None and int(code) in _TRANSIENT_HTTP_STATUS:',
  '        if code is not None and False:  # CONTROL: status code ignored',
  "a provider 5xx was not retried because only prose keywords were consulted"),
 "test_stream_retry.py", "red",
 "The owner kept hitting 'Stream interrupted: Upstream error from DeepInfra: Internal "
 "server error'. The 500 comes from the upstream provider, but DeskPilot owns the "
 "decision to retry, and its keyword list had 'server_error' with an UNDERSCORE - an "
 "SDK enum spelling no provider writes in prose - so every check returned False and the "
 "one retry that exists was never attempted. Fix reads the HTTP status first and adds "
 "the spelled forms. Removing the status branch turns section 2 of the suite red; the "
 "suite also pins the NEGATIVES, because widening a retry predicate without pinning "
 "them would retry rejections and bury the real cause."),
 # ── v1.2.122: the sidebar selection mirror (owner report 2026-12-03)
 # Anchor is the helper's FIRST line, not a call site: the 8-space call string is a
 # substring of the 12-space one (12 spaces contains 8), so anchoring on a call site
 # would match 2x and break_it would abort. Disabling the body kills both paths at once.
 ("c236_stale_selection_mirror", ("deskpilot.py",
  '        visible = getattr(self, "_chat_visible", None)',
  '        return  # CONTROL: mirror never repaired',
  "load_chat() no longer repairs the sidebar selection mirror"),
  "test_chat_selection_sync.py", "red",
  "Owner: 'create a new chat, click it, click the pencil - it renames the PREVIOUS "
  "chat'. selected_chat_id() reads the listbox selection FIRST, and load_chat() set "
  "only current_chat_id, so the two disagreed after new_chat(). rename_chat() and "
  "delete_chat() take no cid - they re-derive the target from that mirror, so the same "
  "defect sat under the X button where it would have DELETED the previous chat. "
  "Clicking the row could not repair it either: load_chat() early-returns when the chat "
  "is already current, which is why the fix syncs on BOTH paths.")
,
 # ── v1.2.122: EntryShim.delete() had its range form INVERTED
 # Found by test_chat_selection_sync.py failing, not by reading. delete(0, "end")
 # KEEPS everything from `first` instead of removing it, so the one call the app
 # makes - _clear_chat_search() - deleted nothing. Reachable from Api.open_hit().
 ("c237_entryshim_delete_inverted", ("web_shim.py",
  '            self._value = s[:a]\n',
  '            self._value = s[a:]\n',
  "EntryShim.delete(first, \"end\") keeps the tail instead of removing it"),
  "test_chat_selection_sync.py", "red",
  "The shim's whole contract is honesty: Tk delete(0,'end') clears, the shim "
  "returned _value[0:] and left the text intact. _clear_chat_search() then inserted "
  "the placeholder AFTER the stale query, so clicking a search result left the box "
  "reading '🔎 Search chats…UNIQUE' with the sidebar still filtered. "
  "The mutation is a one-token swap so the file still parses - a control that turns "
  "red via SyntaxError stays red for any change and proves nothing."),
    # ── v1.2.123: the settings-store guard, queue coalescing, distinguishable failure,
    # and the bridge error contract. Each mutation restores the exact defect the fix removed.
    ("c238_settings_load_swallows_corruption", ("deskpilot.py",
     "        raw_bytes, read_err = _salvage_bytes(SETTINGS_FILE)",
     "        raw_bytes, read_err = (b'', None)  # CONTROL: pretend the read succeeded",
     "load_settings swallows a corrupt settings file again"),
     "test_settings_guard_b1.py", "red",
     "The pre-1.2.123 body was `except Exception: pass`, so a corrupt settings file "
     "returned pristine defaults to a caller that could not tell, and the next save "
     "wrote those defaults over the real file. Every saved setting vanished with no "
     "message. The mutation makes the read look successful but yields no bytes, so the "
     "parse fails and the old swallow path is exercised."),
    ("c239_settings_save_overwrites_defaults", ("deskpilot.py",
     "    if SETTINGS_LOAD_FAILURE_NOTE and _settings_look_default(settings):",
     "    if False and SETTINGS_LOAD_FAILURE_NOTE and _settings_look_default(settings):",
     "the defaults-over-content refusal removed from save_settings"),
     "test_settings_guard_b1.py", "red",
     "save_chats has refused an empty-over-content write since the 2026-10-30 loss; "
     "save_settings had no equivalent, so after a failed load the very next save "
     "destroyed the file. The mutation disables the guard and the file is overwritten."),
    ("c240_ui_queue_key_ignored", ("deskpilot.py",
     "        if key is None:",
     "        if True:  # CONTROL: every post takes the unkeyed path",
     "coalescing disabled - every repaint queues"),
     "test_settings_guard_b1.py", "red",
     "The unbounded queue is only dangerous because high-frequency idempotent repaints "
     "accumulate behind a blocked pump. With coalescing disabled five gauge posts queue "
     "five callbacks instead of one, which is the accumulation the fix removes."),
    ("c241_ui_coalesce_slot_leaks", ("deskpilot.py",
     "                    if self._ui_coalesce.get(k) is s:",
     "                    if False:  # CONTROL: never release the slot",
     "the coalescing slot is never released after its callback runs"),
     "test_settings_guard_b1.py", "red",
     "A slot that is not released means the key stays occupied forever, so every later "
     "post for that key is treated as a duplicate and dropped - the opposite failure: "
     "silently losing every subsequent repaint instead of accumulating them."),
    ("c242_ledger_failure_indistinguishable", ("deskpilot.py",
     '        _LEDGER_LAST_ERROR = "%s: %s" % (type(e).__name__, e)',
     '        _LEDGER_LAST_ERROR = "empty"  # CONTROL: I/O failure reported as empty',
     "an I/O failure reports the same reason as an empty entry"),
     "test_settings_guard_b1.py", "red",
     "A bare None used to mean both 'nothing to append' and 'the disk refused'. The "
     "second case is the one where the ledger silently stops recording, so reporting it "
     "as 'empty' restores exactly the ambiguity the fix removed."),
    ("c243_checkpoint_failure_silent", ("deskpilot.py",
     '            self._cp_last_error = "%s: %s" % (type(e).__name__, e)',
     '            pass  # CONTROL: swallow the checkpoint failure again',
     "a failed checkpoint records no reason"),
     "test_settings_guard_b1.py", "red",
     "The checkpoint is the safety net under Revert. When it failed silently a later "
     "Revert restored nothing, or stale bytes, and the user was never told the snapshot "
     "had never been taken."),
    ("c244_state_or_discards_error", ("web_main.py",
     "        return r if self._is_error(r) else self._state()",
     "        return self._state()  # CONTROL: discard the mutation's error",
     "a failed mutator returns fresh state as if it had worked"),
     "test_settings_guard_b1.py", "red",
     "This is NEW-1: 26 of 34 bridge methods did exactly this. The page receives valid "
     "state with no error key, repaints as though the delete or rename had succeeded, and "
     "the toast never fires. A failed mutation and a successful no-op look identical."),
    ("c245_state_passes_error_dict_through", ("web_main.py",
     "        if self._is_error(v):",
     "        if False:  # CONTROL: the error dict is chrome state",
     "an error payload is handed to the page as chrome state"),
     "test_settings_guard_b1.py", "red",
     "NEW-2: _call's failure value IS a dict, so a bare isinstance check passes it "
     "through. The page's `if (r && r.chats)` guard is then false, so nothing repaints "
     "and no message appears - a frozen UI with no explanation."),
    ("c246_memory_index_write_not_atomic", ("deskpilot.py",
     "                _atomic_write(idx_path, new_text)",
     '                idx_path.write_bytes(new_text.encode("utf-8"))  # CONTROL',
     "the workspace index is written non-atomically again"),
     "test_settings_guard_b1.py", "red",
     "Every other data write in this file goes through _atomic_write since the 2026-10-30 "
     "NUL-zeroing. The index write bypassed it, so a crash mid-write could truncate "
     "MEMORY.md while memory_note's docstring promised nothing else had changed."),
    # ---- v1.2.145: the 2026-12-06 agent trial ------------------------------------------------
    ("c247_search_drops_child_copy", ("deskpilot.py",
     "            if child_str and (fs == child_str or fs.startswith(_dir_prefix(child_str))):",
     "            if False:  # CONTROL",
     "search_files forgets the subagent's own copy again"),
     "test_agent_search_h.py", "red",
     "A child's copy sits outside the File Workspace; _safe_path lets it read there, but the "
     "per-file re-check dropped every file and the search reported 0 scanned."),
    ("c248_agent_copies_searched", ("deskpilot.py",
     '    "_agents"})',
     "    })  # CONTROL",
     "search_files descends into _agents again"),
     "test_agent_search_h.py", "red",
     "Each leftover agent copy repeats every match - the trial's agent found 20 copies of one "
     "file and read the wrong one."),
    ("c249_backup_folders_searched", ("deskpilot.py",
     'SEARCH_SKIP_SUFFIXES = (".old", ".bak", ".orig")   # backup folders ("deskpilot_web.old")',
     "SEARCH_SKIP_SUFFIXES = ()  # CONTROL",
     "search_files descends into *.old / *.bak backup folders again"),
     "test_agent_search_h.py", "red",
     "Backup trees duplicate the real one; their hits are stale code presented as current."),
    ("c250_skipped_folders_walked", ("deskpilot.py",
     "                dirnames[:] = keep",
     "                pass  # CONTROL",
     "search_files walks INTO skipped folders again"),
     "test_agent_search_h.py", "red",
     "rglob-then-filter walked every skipped folder - a cluttered workspace took 1 m 43 s."),
    ("c251_zero_result_unexplained", ("deskpilot.py",
     "            out += search_zero_hint(rx, files, root, scanned, out_of_scope, glob_miss)",
     "            pass  # CONTROL",
     "a zero search result is bare again"),
     "test_agent_search_h.py", "red",
     "A model reads a bare 0 as proof the file does not exist; it searched contents for a name."),
    ("c252_readonly_hire_unannounced", ("deskpilot.py",
     "            elif self._agent_will_be_readonly(j):",
     "            elif False:  # CONTROL",
     "delegate_task no longer says an agent will be read-only"),
     "test_agent_search_h.py", "red",
     "The lead then promises a workspace copy and run_shell to an agent that has neither."),
    ("c253_model_not_on_rows", ("deskpilot.py",
     '                "model": str(getattr(job, "model", "") or ""),',
     "                # CONTROL",
     "the agent's model is not written to its durable row"),
     "test_agent_search_h.py", "red",
     "The Agents tab cannot say which model ran; the model's own answer is no evidence."),
    ("c254_roster_model_dropped", ("deskpilot.py",
     '                            "model": j.model or "",                     # v1.2.145',
     '                            "model": "",  # CONTROL',
     "the roster row drops the live agent's model"),
     "test_agent_search_h.py", "red",
     "A working agent's card shows the endpoint but not the model behind it."),
    # ---- v1.2.145: the tool strip folds; the agent tools fold under one header ---------------
    ("c255_strip_fold_ignored", ("web_ui.html",
     '  if (strip) strip.classList.toggle("collapsed", !!S.tools_collapsed);',
     '  if (false) strip.classList.toggle("collapsed", !!S.tools_collapsed);  /* CONTROL */',
     "the page ignores the folded-strip state"),
     "test_tool_strip_fold_h.py", "red",
     "The heading would flip its arrow while every chip stayed on screen."),
    ("c256_agent_group_never_folds", ("web_main.py",
     "                if open_:",
     "                if True:  # CONTROL",
     "a folded agent group still lists its six chips"),
     "test_tool_strip_fold_h.py", "red",
     "The header would add a seventh chip instead of replacing six."),
    ("c257_group_bulk_reuses_mcp_snapshot", ("web_main.py",
     '            prev = self.w.settings.setdefault("tool_group_snapshot", {})',
     '            prev = self.w.settings.setdefault("mcp_group_snapshot", {})  # CONTROL',
     "the agent group's undo snapshot shares the MCP key"),
     "test_tool_strip_fold_h.py", "red",
     "Two bulk features reading one key: undoing one would clobber the other's saved mix."),
    ("c258_agent_header_routes_to_mcp", ("web_ui.html",
     '        if (t.builtin) call("toggle_tool_group", t.server);',
     '        if (false) call("toggle_tool_group", t.server);  /* CONTROL */',
     "the agent header's arrow calls the MCP fold"),
     "test_tool_strip_fold_h.py", "red",
     "toggle_mcp_group('agents') finds no server: the arrow would do nothing."),
    # ── v1.2.146 SOW 2026-12-06 H1: the Agents folder and the team names ──
    ("c259_agents_dir_ignored", ("deskpilot.py",
     "        return Path(_AGENTS_DIR_OVERRIDE)",
     "        return BASE_DIR / AGENT_WORKSPACE_DIR  # CONTROL",
     "the Agents folder setting is ignored"),
     "test_agent_dirs_h1.py", "red",
     "Agents would keep working inside the install folder, wiped by every reinstall."),
    ("c260_load_settings_skips_agents_dir", ("deskpilot.py",
     "    sync_agents_dir(s)                 # v1.2.146 (H1)",
     "    pass  # CONTROL",
     "load_settings does not apply agents_dir"),
     "test_agent_dirs_h1.py", "red",
     "The setting would work until the next restart, then silently fall back to the app folder."),
    ("c261_busy_name_reused", ("deskpilot.py",
     "        if w and w not in busy:",
     "        if w:  # CONTROL",
     "a requested team name is given even while another agent holds it"),
     "test_agent_dirs_h1.py", "red",
     "Two agents would share one folder and overwrite each other's work."),
    ("c262_names_per_chat", ("deskpilot.py",
     "            nm = agent_name_canon(j.name)",
     '            nm = agent_name_canon(j.name) if j.chat_id == self._ctx_chat_id() else ""  # CONTROL',
     "team names are only unique within one chat"),
     "test_agent_dirs_h1.py", "red",
     "The folders are shared: a second chat's Julie would land in the first chat's Julie folder."),
    ("c263_reuse_deletes_old_work", ("deskpilot.py",
     "        agent_park_folder(d)",
     "        shutil.rmtree(str(d), ignore_errors=True)  # CONTROL",
     "reusing a name deletes the earlier agent's folder"),
     "test_agent_dirs_h1.py", "red",
     "A retired agent's unapplied changes would vanish the moment its name was hired again."),
    ("c264_locate_ignores_owner", ("deskpilot.py",
     "        if not u or owner == u:",
     "        if True:  # CONTROL",
     "apply trusts a row's path even when the folder now belongs to another agent"),
     "test_agent_dirs_h1.py", "red",
     "Applying an old agent would copy the NEW agent's half-done work into the real files."),
    ("c265_prune_eats_team_folders", ("deskpilot.py",
     "                and not agent_name_canon(d.name)]",
     "                ]  # CONTROL",
     "pruning deletes team folders by age"),
     "test_agent_dirs_h1.py", "red",
     "An idle agent's folder would be deleted under it, and the owner's folders would disappear."),
    ("c266_search_enters_agents_dir", ("deskpilot.py",
     "                    if search_skip_dir(d) or (_agents_low and os.path.normcase(",
     "                    if search_skip_dir(d) or (False and os.path.normcase(  # CONTROL",
     "search_files walks into the Agents folder"),
     "test_agent_dirs_h1.py", "red",
     "Every search of the working directory would return each match once per agent copy."),
    ("c267_copy_includes_agents_dir", ("deskpilot.py",
     "                if agent_root_low and os.path.normcase(e.path).lower() == agent_root_low:",
     "                if False:  # CONTROL",
     "a filtered copy of the working directory copies the Agents folder"),
     "test_agent_dirs_h1.py", "red",
     "Each agent's copy would carry every other agent's copy, growing without end."),
    ("c268_all_busy_never_retires", ("deskpilot.py",
     '            if self._agent_retire(j, "every team name was in use"):',
     "            if False:  # CONTROL",
     "with all names taken, an idle agent is never retired to free one"),
     "test_agent_dirs_h1.py", "red",
     "Nine idle agents would block every new hire until the lead noticed."),
    # ── v1.2.146 SOW 2026-12-06 H2: DeskPilot work copies from the owner's source folder ──
    ("c269_profile_copies_running_app", ("deskpilot.py",
     "    sdir = agent_self_source()        # H2: the owner's source folder when set, else BASE_DIR",
     "    sdir = BASE_DIR  # CONTROL",
     "the DeskPilot copy comes from the running app, not the source folder"),
     "test_agent_selfsource_h2.py", "red",
     "In the installed app there is nothing to copy; from source, agents would edit a stale tree."),
    ("c270_record_names_running_app", ("deskpilot.py",
     '        _agent_write_source(root, {"kind": "profile", "source": str(sdir),       # Batch F/H2',
     '        _agent_write_source(root, {"kind": "profile", "source": str(BASE_DIR),  # CONTROL',
     "the copy records the running app as its source"),
     "test_agent_selfsource_h2.py", "red",
     "Apply would write the agent's changes into the install, lost at the next install."),
    ("c271_readonly_ignores_setting", ("deskpilot.py",
     '            return ""                           # H2: the owner\'s source folder (validated)',
     "            pass  # CONTROL",
     "an installed build stays read-only even with the source folder set"),
     "test_agent_selfsource_h2.py", "red",
     "The lead would be told READ-ONLY and keep the work to itself."),
    ("c272_source_files_not_checked", ("deskpilot.py",
     "    missing = [n for n in SELF_SOURCE_REQUIRED if not (rp / n).is_file()]",
     "    missing = []  # CONTROL",
     "any folder is accepted as the DeskPilot source"),
     "test_agent_selfsource_h2.py", "red",
     "A typo'd folder would be accepted and every agent would get an empty copy."),
    ("c273_source_outside_workspace_allowed", ("deskpilot.py",
     "        if Path(fw).is_dir() and not (low == fwl or low.startswith(_dir_prefix(fwl))):",
     "        if False:  # CONTROL",
     "a source folder outside the File Workspace is accepted"),
     "test_agent_selfsource_h2.py", "red",
     "Every apply would then be refused by the File Workspace check, after the work was done."),
    ("c274_load_settings_skips_source", ("deskpilot.py",
     "    sync_deskpilot_source(s)           # v1.2.146 (H2) - before agents_dir, which checks it",
     "    pass  # CONTROL",
     "load_settings does not apply deskpilot_source_dir"),
     "test_agent_selfsource_h2.py", "red",
     "The setting would work until the next restart, then agents would be read-only again."),
    ("c275_source_root_is_running_app", ("deskpilot.py",
     '        return {"kind": "profile", "root": str(agent_self_source()), "error": ""}   # H2',
     '        return {"kind": "profile", "root": str(BASE_DIR), "error": ""}  # CONTROL',
     "DeskPilot work is said to come from the running app"),
     "test_agent_selfsource_h2.py", "red",
     "The read-only check and the brief would describe a tree the agent never gets."),
    ("c276_guard_skips_source_folder", ("deskpilot.py",
     "        _real_tree = bool(_SELF_SOURCE_OVERRIDE) or \\",
     "        _real_tree = False and \\",
     "a source folder that lost its files still gets a near-empty copy"),
     "test_agent_selfsource_h2.py", "red",
     "The agent would spend its whole budget discovering it has no code."),
    ("c277_agents_inside_source_allowed", ("deskpilot.py",
     "    if _SELF_SOURCE_OVERRIDE:                                     # H2",
     "    if False:  # CONTROL",
     "the Agents folder may sit inside the DeskPilot source folder"),
     "test_agent_selfsource_h2.py", "red",
     "Every agent copy of the source would carry the other agents' copies."),
    # ── v1.2.146 SOW 2026-12-06 H3: only the main AI applies ──
    ("c278_agent_commands_in_real_tree", ("deskpilot.py",
     "        if aws and os.path.isdir(aws):",
     "        if False:  # CONTROL",
     "an agent's commands start in the File Workspace again"),
     "test_agent_lead_apply_h3.py", "red",
     "An agent's test run or relative write would land in the owner's real files."),
    ("c279_tripwire_off", ("deskpilot.py",
     '                    if not jail_err and t["name"] in ("run_shell", "run_javascript"):',
     "                    if False:  # CONTROL",
     "commands naming the real tree are not caught"),
     "test_agent_lead_apply_h3.py", "red",
     "An agent copying its fix over the real file would reach the permission card unflagged."),
    ("c280_tripwire_trips_on_own_folder", ("deskpilot.py",
     '    t = t.replace(wsn, "<ws>")',
     "    pass  # CONTROL",
     "the tripwire refuses commands that name the agent's own folder"),
     "test_agent_lead_apply_h3.py", "red",
     "When the copy sits inside its source, every command naming the copy would be refused."),
    ("c281_agent_offered_apply", ("deskpilot.py",
     "        allowed = AGENT_ALLOWED_TOOLS | (AGENT_WRITE_TOOLS if workspace else frozenset())",
     '        allowed = AGENT_ALLOWED_TOOLS | (AGENT_WRITE_TOOLS if workspace else frozenset()) | {"apply_agent_changes"}  # CONTROL',
     "agents are offered apply_agent_changes"),
     "test_agent_lead_apply_h3.py", "red",
     "An agent would see a tool for writing the real tree in its own list."),
    ("c282_report_without_paths", ("deskpilot.py",
     "            if _wsr:",
     "            if False:  # CONTROL",
     "the report no longer names the agent's folder and files"),
     "test_agent_lead_apply_h3.py", "red",
     "The lead would get a diff but not where the files are, so it cannot take them file by file."),
    # ── v1.2.146 SOW 2026-12-06 H4: two reviewers check every change - report only ──
    ("c283_no_review_started", ("deskpilot.py",
     '            if want_review and new == "idle":',
     "            if False:  # CONTROL",
     "an edit agent's finished changes are not reviewed"),
     "test_agent_review_h4.py", "red",
     "The lead would apply unreviewed work - the whole point of H4."),
    ("c284_reviewer_may_write", ("deskpilot.py",
     "        if name not in REVIEW_TOOLS:",
     "        if False:  # CONTROL",
     "a reviewer's write / shell calls are run instead of refused"),
     "test_agent_review_h4.py", "red",
     "A report-only reviewer could change the agent's copy (or run commands)."),
    ("c285_inbox_announces_during_review", ("deskpilot.py",
     "                    and j.report_text and not self._agent_reviewing(j)]",
     "                    and j.report_text]  # CONTROL",
     "the team inbox announces work while its reviews still run"),
     "test_agent_review_h4.py", "red",
     "The lead would act on the work before the findings arrive."),
    ("c286_check_agents_hands_over_early", ("deskpilot.py",
     "            elif self._agent_reviewing(j):",
     "            elif False:  # CONTROL",
     "check_agents delivers the report before the reviews end"),
     "test_agent_review_h4.py", "red",
     "check_agents would hand over a report with no reviews in it."),
    ("c287_no_round_cap", ("deskpilot.py",
     "            return ignore_cap or job.review_rounds < AGENT_REVIEW_AUTO_ROUNDS",
     "            return True  # CONTROL",
     "automatic reviews never stop"),
     "test_agent_review_h4.py", "red",
     "A long fix-review loop would pay for two reviewers on every follow-up."),
    ("c288_consultant_never_reviews", ("deskpilot.py",
     "    if not (url and key and mdl):",
     "    if True:  # CONTROL",
     "the consultant is never used as the second reviewer"),
     "test_agent_review_h4.py", "red",
     "Only one reviewer would run even with a consultant set up."),
    ("c289_same_model_twice", ("deskpilot.py",
     '    if mdl == a["model"] and url.rstrip("/") == a["url"].rstrip("/"):',
     "    if False:  # CONTROL",
     "the same model is run as both reviewers"),
     "test_agent_review_h4.py", "red",
     "Two copies of one model cost double and add no second opinion."),
    ("c290_no_inline_fallback", ("deskpilot.py",
     '                    if step == 0 and "tool" in str(e).lower():',
     "                    if False:  # CONTROL",
     "a consultant without tools just fails"),
     "test_agent_review_h4.py", "red",
     "A consultant model that cannot call tools would never review anything."),
    ("c291_both_not_marked", ("deskpilot.py",
     "    if len(locs) == 2 and locs[0] & locs[1]:",
     "    if False:  # CONTROL",
     "places both reviewers raised are not marked"),
     "test_agent_review_h4.py", "red",
     "The lead loses the strongest signal: two models agreeing on one place."),
    ("c292_apply_silent_on_findings", ("deskpilot.py",
     '        elif int(rv.get("findings") or 0):',
     "        elif False:  # CONTROL",
     "apply_agent_changes says nothing about open findings"),
     "test_agent_review_h4.py", "red",
     "The lead could apply reviewed-and-flagged work without a reminder."),
    # ── v1.2.146 SOW 2026-12-06 H5: a tool that never returns is caught ──
    ("c293_no_tool_limit", ("deskpilot.py",
     "            if time.time() - t0 >= limit:",
     "            if False:  # CONTROL",
     "a tool call that never returns is waited for forever"),
     "test_agent_tool_timeout_h5.py", "red",
     "The trial's ag1: an agent sat minutes in one search_files with nothing to stop it."),
    ("c294_search_ignores_deadline", ("deskpilot.py",
     "            if tool_deadline_passed():\r\n                timed_out = True\r\n                break",
     "            if False:  # CONTROL\r\n                timed_out = True\r\n                break",
     "search_files ignores its deadline while reading files"),
     "test_agent_tool_timeout_h5.py", "red",
     "A slow search would hit the hard limit and return nothing instead of what it found."),
    ("c295_handler_loses_agent_state", ("deskpilot.py",
     "            for k, v in snap.items():",
     "            for k, v in {}.items():  # CONTROL",
     "the limited handler runs without the agent's state"),
     "test_agent_tool_timeout_h5.py", "red",
     "The handler would read and write outside the agent's copy - the jail lives in that state."),
    ("c296_stuck_tool_not_flagged", ("deskpilot.py",
     "        if job.state == \"running\":\r\n            stuck = [",
     "        if False:  # CONTROL\r\n            stuck = [",
     "a still-stuck tool call is not shown as hung"),
     "test_agent_tool_timeout_h5.py", "red",
     "The owner would see a healthy agent while one of its calls is wedged."),
    ("c297_ui_thread_moved", ("deskpilot.py",
     "                threading.current_thread() is _ui_thread():",
     "                False:  # CONTROL",
     "a call on the UI thread is moved to a worker"),
     "test_agent_tool_timeout_h5.py", "red",
     "A handler that posts to the UI and waits would wait for itself."),
    ("c298_stop_does_not_unwind", ("deskpilot.py",
     "            if can_abort and self._abort_requested():",
     "            if False:  # CONTROL",
     "Stop does not unwind a waiting tool call"),
     "test_agent_tool_timeout_h5.py", "red",
     "Pressing Stop would leave the lead waiting out the whole limit."),
    # ── v1.2.146 SOW 2026-12-06 H6: the agent team's UI and settings ──
    ("c299_folder_check_leaks_globals", ("deskpilot.py",
     "            _AGENTS_DIR_OVERRIDE, _SELF_SOURCE_OVERRIDE, _ACTIVE_FILE_WORKSPACE = saved",
     "            pass  # CONTROL",
     "the live folder check leaves the form's folders in the app's settings"),
     "test_agent_ui_h6.py", "red",
     "A folder merely typed in the form would become the one agents use."),
    ("c300_save_accepts_bad_folder", ("next/settings_window.py",
     "            if ferr:",
     "            if False:  # CONTROL",
     "Save accepts a refused agent folder"),
     "test_agent_ui_h6.py", "red",
     "The app would fall back to the default folder silently and the owner would not know."),
    ("c301_folder_link_opens_card", ("web_ui.html",
     "    if (fo) {",
     "    if (false) {",
     "the row's folder link does nothing of its own"),
     "test_agent_ui_h6.py", "red",
     "Clicking the folder would open the card instead of the folder."),
    ("c302_no_review_section", ("web_ui.html",
     "      c += agentReviewHtml(L);",
     "      c += '';",
     "the agent window has no Review section"),
     "test_agent_ui_h6.py", "red",
     "The reviewers' findings would be buried in the report with no summary of who found what."),
    ("c303_review_shown_twice", ("web_ui.html",
     "        if (rcut >= 0) rep = rep.slice(0, rcut)",
     "        if (false) rep = rep.slice(0, rcut)",
     "the Report box repeats the review"),
     "test_agent_ui_h6.py", "red",
     "The same findings would appear twice in one card."),
    ("c304_copy_loses_review", ("web_ui.html",
     "          ? panelAgentOut.report : pre.textContent;",
     "          ? pre.textContent : pre.textContent;",
     "copy gives only the shortened report"),
     "test_agent_ui_h6.py", "red",
     "Copying a report to share it would silently drop the reviews."),
    ("c305_no_poll_during_review", ("web_ui.html",
     '  return !!(L && ((L.review && L.review.state === "reviewing")',
     '  return !!(false && ((L.review && L.review.state === "reviewing")',
     "the window stops polling while a review runs"),
     "test_agent_ui_h6.py", "red",
     "The findings would never appear until the card was re-opened."),
    ("c306_finished_row_folder_wont_open", ("deskpilot.py",
     '                path = str(path or "")',
     '                path = ""  # CONTROL',
     "a finished agent's folder link does not open"),
     "test_agent_ui_h6.py", "red",
     "The folder of a retired agent - where its unapplied work is - could not be reached."),
    ("c307_popout_without_review", ("web_main.py",
     "  if (R) {",
     "  if (false) {",
     "the pop-out window has no Review section"),
     "test_agent_ui_h6.py", "red",
     "An agent watched in its own window would never show what the reviewers found."),
    ("c308_no_live_folder_check", ("next/settings_ui.html",
     "                          if (f.check) scheduleFolderCheck(); };",
     "                          };",
     "typing a folder does not re-check it"),
     "test_agent_ui_h6.py", "red",
     "The red/green line would keep judging the old value while the owner types a new one."),
    ('c309_general_job_takes_specialist', ('deskpilot.py',
     'key=lambda x: (bool(team[x]["role"]),',
     'key=lambda x: (0,',
     'a general job takes the first free name, role or not'),
     'test_agent_team_147.py', "red",
     "The owner's specialists would be used up on general jobs and busy when needed."),
    ('c310_standin_without_the_role', ('deskpilot.py',
     '            src = w\r\n',
     '            src = got  # CONTROL\r\n',
     'a stand-in gets its own (blank) settings'),
     'test_agent_team_147.py', "red",
     "A stand-in for the reviewer would review with none of the owner's instructions or model."),
    ('c311_roles_not_told', ('deskpilot.py',
     '            enabled_tools = with_team_roles(enabled_tools, self.settings)',
     '            enabled_tools = list(enabled_tools)',
     'the main AI is never sent the roles'),
     'test_agent_team_147.py', "red",
     'Roles would be saved and never used: the main AI cannot pick an agent it was not told about.'),
    ('c312_role_on_a_general_job', ('deskpilot.py',
     '        elif team[got]["role"] and w != got:',
     '        elif False:  # CONTROL',
     'a specialist covering a general job keeps its role text'),
     'test_agent_team_147.py', "red",
     "A build job would carry a reviewer's instructions."),
    ('c313_rehire_drops_unapplied', ('deskpilot.py',
     '        if agent_unapplied(ws):',
     '        if False:  # CONTROL',
     'an idle specialist is let go with unapplied work in its copy'),
     'test_agent_team_147.py', "red",
     'Asking for the specialist again would retire the hire whose changes nobody applied yet.'),
    ('c314_restart_adds_role_twice', ('deskpilot.py',
     '            if team and picked:',
     '            if picked:  # CONTROL',
     'a restart applies the Team settings on top of the stored background'),
     'test_agent_team_147.py', "red",
     'Each restart would add the role text again.'),
    ('c315_team_card_does_not_save', ('next/settings_ui.html',
     '    box.addEventListener("change", async () => {',
     '    box.addEventListener("never", async () => {',
     'editing a Team card saves nothing'),
     'test_agent_team_147.py', "red",
     'The owner would fill in roles, close the window and lose them.'),
    ('c316_lead_overrides_fixed_model', ('deskpilot.py',
     '            endpoint = ep or "main"',
     '            endpoint = endpoint or ep or "main"',
     "the main AI's endpoint beats the model the owner fixed"),
     'test_agent_team_147.py', "red",
     'An agent the owner set to one model would quietly run on another.'),
    ('c317_fixed_top_bar_height', ('web_ui.html',
     '.shell{display:flex; flex:1 1 0; min-height:0}',
     '.shell{display:flex; flex:0 0 calc(100% - 49px); min-height:0}',
     'the page assumes a one-line top bar'),
     'test_window_fit_147.py', "red",
     'With the pills on two lines the controls row is cut off the bottom of the window.'),
    ('c318_agent_card_too_wide', ('web_ui.html',
     '.aft{ display:flex; flex-wrap:wrap;',
     '.aft{ display:flex;',
     "an agent card's badges stay on one line"),
     'test_window_fit_147.py', "red",
     'The folder link pushes the card out of the panel, and the state badge out of sight.'),
    ('c319_pyc_is_agent_work', ('deskpilot.py',
     '            parts[-1].endswith((".pyc", ".pyo")) or\r\n            bool({"__pycache__", ".pytest_cache"} & set(parts[:-1])) or\r\n',
     '',
     "compiled files count as the agent's changes"),
     'test_window_fit_147.py', "red",
     "Applying an agent's work would copy compiled files into the real tree."),
    ('c320_stray_chat_file_is_work', ('deskpilot.py',
     'parts in (["deskpilot_chats.json"], [',
     'parts in ([',
     'a chat file a test left in the copy counts as work'),
     'test_window_fit_147.py', "red",
     "Applying everything could put a test's chat file beside the real source."),
    ('c321_no_offline_fallback', ('deskpilot.py',
     '                    _sw = self._agent_to_main(ep, err, _job)',
     '                    _sw = None  # CONTROL',
     'an offline model ends the agent'),
     'test_agent_models_148.py', "red",
     'An agent set to the consultant would be unusable whenever that model is off.'),
    ('c322_blip_moves_the_job', ('deskpilot.py',
     '                    if offline_retry_ok and "timed out" not in err.lower():',
     '                    if False:  # CONTROL',
     'one failed request moves the job to the main model'),
     'test_agent_models_148.py', "red",
     'A hiccup of the free local model would cost money on the main one.'),
    ('c323_fallback_not_told', ('deskpilot.py',
     '            if fell_back and job.fell_why:',
     '            if False:  # CONTROL',
     'the report does not say the model was offline'),
     'test_agent_models_148.py', "red",
     "Work by the main model would pass for a second model's opinion."),
    ('c324_followup_stays_on_main', ('deskpilot.py',
     '        if job.fell_back:                    # v1.2.148',
     '        if False:                    # CONTROL',
     'the card keeps saying offline after the model is back'),
     'test_agent_models_148.py', "red",
     "The owner would see 'offline' for a model that is doing the work."),
    ('c325_empty_review_not_asked_again', ('deskpilot.py',
     '                        text = str(getattr(ask(kw), "content", "") or "").strip()\r\n',
     '                        pass  # CONTROL\r\n',
     "a reviewer's empty answer is not asked again"),
     'test_agent_models_148.py', "red",
     'One reviewer would keep dropping out although a second ask gets its review.'),
    ('c326_empty_review_is_clean', ('deskpilot.py',
     '                out["error"] = "" if text else "it returned an empty answer twice"',
     '                out["error"] = ""',
     'an empty review counts as no findings'),
     'test_agent_models_148.py', "red",
     'Work nobody read would look reviewed.'),
    ('c327_failed_review_badge_clean', ('deskpilot.py',
     '    asked, bad = len(rv.get("reviewers") or []), len(rv.get("failed") or [])',
     '    asked, bad = len(rv.get("reviewers") or []), 0',
     'the badge ignores failed reviewers'),
     'test_agent_models_148.py', "red",
     'One review, or none, would look like two.'),
    ('c328_progress_notes_are_work', ('deskpilot.py',
     '            parts == ["progress.md"] or\r\n',
     '',
     "an agent's PROGRESS.md counts as a change"),
     'test_agent_models_148.py', "red",
     'Agents that changed nothing would get paid reviews and never be free again.'),
    ('c329_pending_not_updated', ('deskpilot.py',
     '                        j.pending_n = left',
     '                        pass  # CONTROL',
     'the card keeps its count after an apply'),
     'test_agent_models_148.py', "red",
     "'Changes to apply' would stay on work that is already in."),
    ('c330_finished_not_folded', ('web_ui.html',
     '.afin.shut{ display:none; }',
     '.afin.shut{ }',
     'finished agents are never folded away'),
     'test_agent_models_148.py', "red",
     'The tab would fill up with old agents again.'),
    ('c331_half_review_is_green', ('web_ui.html',
     '/reviewing|failed| of /',
     '/reviewing/',
     'a review with a failed reviewer is green'),
     'test_agent_models_148.py', "red",
     'Green would no longer mean that both models reviewed it.'),
    ('c332_popout_wrong_agent', ('web_ui.html',
     'call("panel_agent_popout", po.dataset.pop)',
     'call("panel_agent_popout", (panelAgentSel || {}).id)',
     'Pop out on a closed card has no agent'),
     'test_agent_models_148.py', "red",
     'The button on a card would open nothing, or another agent.'),
    ('c333_reviewer_token_cap', ('deskpilot.py',
     '            if is_anthropic_url(rv["url"]):',
     '            if True:  # CONTROL',
     "every reviewer request has a token cap again"),
     'test_agent_models_148.py', "red",
     'A thinking model could spend the cap before it writes its review.'),
    ('c334_reply_limit_ignored', ('deskpilot.py',
     '            _cap = agent_reply_cap(self.settings)',
     '            _cap = AGENT_OUTPUT_CEILING',
     "the agents ignore the reply limit in Settings"),
     'test_agent_models_148.py', "red",
     'The owner would set a limit that does nothing.'),
    ('c335_store_python_first', ('deskpilot.py',
     '            env[k] = os.pathsep.join(keep + last)',
     '            env[k] = os.pathsep.join(last + keep)',
     "the Store shortcut stays ahead of the real Python"),
     'test_side_tabs_149.py', "red",
     'Agents got exit 9009 for `python` on a PC that has Python.'),
    ('c336_reading_interrupted', ('web_ui.html',
     '  if (panelShellSel || panelBgSel !== null) return;       // reading an older command, same tab now',
     '  // CONTROL',
     "a running command closes the older one being read"),
     'test_live_render.py', "red",
     'Live and Shell share a tab now, so auto-open could take the card away on every push.'),
    ('c337_failed_is_errors_only', ('web_ui.html',
     '  const isBad = (x) => x.state === "error" || (x.rc !== null && x.rc !== undefined && x.rc !== 0);',
     '  const isBad = (x) => x.state === "error";',
     "a command with a bad exit code is not counted as failed"),
     'test_side_tabs_149.py', "red",
     'Failed tests end with exit 1, which is what the button is for.'),
    ('c338_python_not_looked_up', ('deskpilot.py',
     '                keep += _installed_python_dirs()',
     '                pass',
     "an installed Python that is not on the PATH is not found"),
     'test_side_tabs_149.py', "red",
     "1.2.149 shipped without this: the test PATH had Python on it, the owner's does not."),
]

# Everything after the CONTROLS list is the RUNNER, so it all belongs behind the guard. It used to
# run on import: `import _negative_control` executed all 195 controls (~10 minutes, and it looked
# exactly like a hang when I did it by accident this session). Guarding only the driver loop would
# have left the two statements above it firing on import anyway - the banner print, and worse the
# stale-copy sweep, which DELETES %TEMP%\negctl_* directories. That would have been a regression in
# disguise: an import that looks cheap and side-effect free but wipes the working copies of a control
# run already in flight.
if __name__ == "__main__":
    print("=== negative controls: each in a fresh copy of the shell ===\n")
    # Clear copies left by an earlier run that crashed partway through, so a previous failure cannot
    # starve this one of space before it starts.
    for stale in ROOT.parent.glob("negctl_*"):
        shutil.rmtree(str(stale), ignore_errors=True)
    bad = []
    # v1.2.120: a selector, so one control can be proven without paying for all of
    # them. A bare run walks every control, and each one costs a fresh copy of the
    # tree plus a full suite run - roughly 20 minutes for the lot. That made "prove
    # this new control is not vacuous" an all-or-nothing job, so in practice it got
    # skipped, or done with an ad-hoc script that was not the harness. Pass control
    # tags (or substrings) as argv to run just those:
    #     py -3 _negative_control.py c235 c234
    # Omitting them keeps the historical full sweep, which is what _gate.py calls.
    # The gate must never pass a filter: a control step that silently covers a
    # subset is how a green gate stops meaning "every fix still fails when the fix
    # is removed".
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    # --parallel=N runs the controls in a thread pool. Measured 2026-12-03: the serial sweep costs
    # 1852 s on a 12-core box because every control waits for its own suite run one at a time, so
    # ~83% of the whole gate is this single step sitting on 11 idle cores. N=6 is the value that
    # keeps the browser-launching suites inside RAM (24 GB box, 35 of 65 suites start Chromium);
    # the N=8 pilot fastfailed two of them with 0xC0000409.
    # --changed=f1,f2 keeps only the controls whose TARGET FILE is listed. That is the question
    # "did my edit break anything", which the full sweep answers at roughly 20x the price: touching
    # web_ui.html needs 75 of 237 controls, not all of them.
    # Both are announced on stdout, and neither is what a ship decision runs. The BARE invocation
    # stays the full serial sweep, which is what _gate.py calls by default.
    par = 0
    changed = None
    for a in sys.argv[1:]:
        if a.startswith("--parallel"):
            par = int(a.split("=", 1)[1]) if "=" in a else 6
        elif a.startswith("--changed"):
            changed = ([x.strip().replace("\\", "/").lower()
                        for x in a.split("=", 1)[1].split(",") if x.strip()] if "=" in a else [])
    if only:
        picked = [c for c in CONTROLS if any(o in c[0] for o in only)]
        missing = [o for o in only if not any(o in c[0] for c in CONTROLS)]
        print("selected %d of %d controls by name: %s"
              % (len(picked), len(CONTROLS), ", ".join(only)))
        if missing:
            # A typo in a tag must be loud. Selecting nothing and reporting a green
            # run is precisely the vacuous-pass shape seen three times in this project.
            print("*** NO CONTROL MATCHES: %s" % ", ".join(missing))
            sys.exit(1)
        if len(picked) != len(CONTROLS):
            print("*** PARTIAL SWEEP - this is NOT the gate's control step")
    else:
        picked = list(CONTROLS)
    if changed is not None:
        picked = [c for c in picked if c[1] and c[1][0].replace("\\", "/").lower() in changed]
        print("SCOPED to %s -> %d of %d controls (a subset is NOT the ship check)"
              % (", ".join(sorted(changed)), len(picked), len(CONTROLS)))
        if not picked:
            # Selecting nothing and reporting green is the vacuous-pass shape again. A typo in a
            # filename must cost the run, not silently certify it.
            print("*** NO CONTROL TARGETS THOSE FILES - nothing was proven")
            sys.exit(1)

    # Cheap pre-check first: an anchor that no longer matches exactly once cannot be applied, and
    # finding that out costs milliseconds here instead of a fresh copy plus a suite run per control.
    live, dead = anchors_ok(picked)
    if dead:
        print("*** %d control(s) cannot be applied - their anchor no longer matches exactly once"
              % len(dead))
        for tag, brk, suite, want, why in dead:
            print("     %-36s in %s" % (tag, brk[0]))
        print("    Re-point them at the current source. A control whose anchor is gone proves nothing,")
        print("    so this is a failure to fix, not a skip.")
        bad.extend((tag, "anchor no longer matches the source") for tag, _b, _s, _w, _y in dead)

    t_start = time.time()
    retry = []          # controls whose suite died without evidence; re-run on an idle machine

    def score(tag, ok, block, why):
        sys.stdout.write(block)
        if not ok:
            bad.append((tag, why))

    if par > 1:
        # Load-sensitive suites run AFTER the pool drains, so they see an idle machine.
        lane = [c for c in live if c[2] not in SERIAL_SUITES]
        solo = [c for c in live if c[2] in SERIAL_SUITES]
        print("running %d controls in a pool of %d, then %d load-sensitive one(s) solo\n"
              % (len(lane), par, len(solo)))
        with ThreadPoolExecutor(max_workers=par) as ex:
            futs = [ex.submit(one_control, *c) for c in lane]
            want = {c[0]: c[3] for c in lane}
            by_tag = {c[0]: c for c in lane}
            for n, f in enumerate(as_completed(futs), 1):
                tag, ok, block, quiet = f.result()
                if quiet:
                    retry.append(by_tag[tag])
                    sys.stdout.write(block + "   (suite died without failing an assertion; "
                                          "queued for a quiet re-run)\n")
                elif not ok:
                    # v1.2.125: THE SUITE-RETRY PATTERN, applied to controls.
                    # A WRONG verdict produced while 7 other suites are eating the CPU is not yet
                    # a finding: a control is a full suite run, and a suite that loses a timing
                    # assertion or a Chromium fastfail under load reports the wrong colour. So a
                    # RED control is queued and re-run ALONE after the pool drains, exactly as
                    # check_suites does with a failing suite.
                    #
                    # This is NOT a flake mask. The re-run happens on an idle machine, and a
                    # genuinely broken guard fails there too - it is then scored as a failure and
                    # reported. A control that passes quiet is printed as "passed on a quiet
                    # re-run" so the load sensitivity stays visible rather than being hidden.
                    # It costs nothing on a healthy run: only controls that ALREADY failed are
                    # re-run, so a green sweep pays zero extra seconds.
                    retry.append(by_tag[tag])
                    sys.stdout.write(block + "   (wrong verdict under load; "
                                          "queued for a quiet re-run)\n")
                else:
                    score(tag, ok, block, "expected %s, got the other thing" % want[tag])
                if n % 25 == 0:
                    print("   ... %d/%d done in %.0fs" % (n, len(lane), time.time() - t_start))
    else:
        retry = [c for c in live if c[2] in SERIAL_SUITES]
        solo = []
        for c in [x for x in live if x[2] not in SERIAL_SUITES]:
            tag, ok, block, quiet = one_control(*c, solo_retry=False)
            if quiet:
                retry.append(c)
            else:
                score(tag, ok, block, "expected %s, got the other thing" % c[3])

    # Everything that wants a quiet machine, run one at a time now that the pool is gone. solo_retry
    # is False here: this IS the quiet attempt, so a second no-evidence result is a real finding and
    # gets reported as NOT PROVEN rather than retried into oblivion.
    quiet_pass = 0
    for c in solo + retry:
        tag, ok, block, _q = one_control(*c, solo_retry=False)
        if ok and c in retry:
            quiet_pass += 1
            sys.stdout.write(block + "   (PASSED on a quiet re-run - it was load, not a regression)\n")
            score(tag, ok, "", "")
        else:
            score(tag, ok, block, "expected %s, got the other thing" % c[3])
    print("\n%d control(s) run in %.0f s (%s%s)"
          % (len(live), time.time() - t_start,
             "pool of %d" % par if par > 1 else "serial",
             ", %d re-run quiet (%d passed)" % (len(retry), quiet_pass) if retry else ""))

    print("\n=== the real tree was never touched ===")
    for f in ("web_shim.py", "deskpilot.py", "web_ui.html"):
        a = (SRC / f).read_bytes()
        print("  %-16s %9d B  CRLF=%6d bare-LF=%d"
              % (f, len(a), a.count(b"\r\n"), a.count(b"\n") - a.count(b"\r\n")))
    print("  copies under %s are disposable" % ROOT)

    print("\n%s  %d control(s) misbehaved" % ("CONTROLS OK" if not bad else "PROBLEM", len(bad)))
    for t, why in bad:
        print("   %s: %s" % (t, why))
    sys.exit(1 if bad else 0)
