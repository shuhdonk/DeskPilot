# -*- coding: utf-8 -*-
r"""v1.2.92: composer spellcheck CORRECTIONS (right-click), not just squiggles.

Owner request, 2026-11-13: "I misspelled windows and has the red wiggly line but
no option to correct it." Then, when offered the Chromium-native route: "chromium
one is fine if it offers to correct spelling, not just red wavy lines and no
option to correct it."

WHY THE CORRECTIONS COME FROM THE APP'S ENGINE AND NOT CHROMIUM (measured, not
assumed - _scratch/_probe6_menu.py drove a real right-click with Win32 input and
screenshotted the resulting native menu):

  * WebView2's native menu, the only place Chromium renders suggestions, carries
    Back / Forward / Reload (Ctrl+R) / Save as / Print (Ctrl+P) / More tools.
    A stray Reload from the composer would wipe an unsent draft. Disqualifying
    on its own, whatever else it contains.
  * Chromium exposes no API to read its suggestions, and Microsoft's spec for
    letting a custom menu fetch them (ICoreWebView2ContextMenuTarget2) is still
    unmerged, so there is no way to feed settings["spellcheck_words"] to it.
  * _probe_native_menu4.py proved the flag itself IS reachable on the UI thread
    (AreDefaultContextMenusEnabled True with DevTools/accelerator keys still
    False) - so this is a product decision, not a technical limit.

So: Chromium keeps drawing the squiggle (free, native, already working), and the
app's own pyspellchecker engine - the one that already honours the saved words -
supplies the candidates inside the existing in-page menu.

⚠ TWO TRAPS THIS FILE HAS ALREADY EATEN, recorded so nobody re-eats them:

1. The suggestion round-trip is ASYNC. A test that reads the menu synchronously
   after dispatching contextmenu sees only Cut/Copy/Paste and would pass against
   a build where suggestions never arrive at all. Every browser check here waits.

2. _browser.run_html wraps assert_js in a NON-async function - `(function(){...})()`
   - so a top-level `await` is a SyntaxError, and the symptom is the misleading
   "result div holds no payload". Return a Promise instead (as test_ctxmenu_ask.py
   and test_panel_render.py do); the harness resolves it.
"""
import atexit
import io
import pathlib
import re
import shutil
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# ── isolate BEFORE importing anything that can save ─────────────────────────
# ⚠ THE TRAP THIS BLOCK EXISTS FOR (I ate it on the first run of this file):
# deskpilot.py resolves SETTINGS_FILE next to the SCRIPT until main() relocates
# it to %LOCALAPPDATA%. This suite calls app.save_settings() for real, so without
# this redirect it created a stray deskpilot_settings.json in the project root -
# which the gate's scratch-hygiene step correctly flagged. DESKPILOT_DATA_DIR is
# NOT honoured by deskpilot.py; the only thing that works is assigning the module
# global, which is what save_settings reads at call time.
import tempfile

import deskpilot as DP

SANDBOX = pathlib.Path(tempfile.mkdtemp(prefix="spelltest_"))
DP.SETTINGS_FILE = SANDBOX / "deskpilot_settings.json"
DP.CHATS_FILE = SANDBOX / "deskpilot_chats.json"

# The suite's own verdict, flipped by the final line, so a crash or an early exit keeps the
# sandbox: sys.exitstatus is NOT set while atexit handlers run, so a handler cannot infer success
# from it. Same pattern test_persistence.py and test_plan_mode_b7.py settled on.
_sandbox_failed = [True]


def _cleanup_sandbox() -> None:
    """Delete this run's sandbox on success; keep it on failure, bounded to the newest 3.

    Without this the suite leaks one directory per run - the exact class of bug that filled the
    drive with 23,490 dpbr_* dirs (76.52 GB) last week. Small here (a settings file), but the
    count is what matters: the gate runs every suite on every ship decision.
    """
    if not _sandbox_failed[0]:
        shutil.rmtree(SANDBOX, ignore_errors=True)
        return
    print("sandbox kept for inspection: %s" % SANDBOX)
    kin = sorted((p for p in SANDBOX.parent.iterdir()
                  if p.name.startswith("spelltest_") and p.is_dir()),
                 key=lambda p: p.stat().st_mtime, reverse=True)[3:]
    for stale in kin:
        shutil.rmtree(stale, ignore_errors=True)


atexit.register(_cleanup_sandbox)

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
WM = (HERE / "web_main.py").read_text(encoding="utf-8", errors="replace")

# ─────────────────────────── 1. the decision is recorded ────────────────────
print("=== 1. why corrections come from the app, not Chromium ===")
check("the native-menu flag is named at the bridge (so nobody re-enables it blindly)",
      "AreDefaultContextMenusEnabled" in WM)
check("and the draft-loss reason is stated there", "unsent" in WM)
check("the page explains it where the menu is built",
      "Chromium renders suggestions only in the native menu" in UI)

# ─────────────────────────── 2. bridge surface ─────────────────────────────
print("\n=== 2. the bridge exposes exactly two spell methods ===")
check("spell_at() exists", re.search(r"\n    def spell_at\(self, text", WM) is not None)
check("spell_add_word() exists",
      re.search(r"\n    def spell_add_word\(self, word", WM) is not None)
check("both are on Api, not WebApp (the page calls them on Api)",
      WM.find("class Api") < WM.find("def spell_at"))
check("spell_at is read-only - it never writes settings",
      "save_settings" not in WM[WM.find("def spell_at"):WM.find("def spell_add_word")])
check("spell_add_word persists through the shared app path",
      "app.save_settings(w.settings)" in WM[WM.find("def spell_add_word"):])
check("and writes the SAME key the Tk build used",
      'settings["spellcheck_words"]' in WM[WM.find("def spell_add_word"):])

# ─────────────────── 3. backend behaviour with a stub engine ───────────────
print("\n=== 3. spell_at() behaviour (stub engine, no 23 MB dictionary) ===")
import web_main as WMOD


class _FakeFreq:
    def __init__(self, d):
        self.dictionary = d


class _FakeChecker:
    """Duck-types what app.spell_scan / app.spell_suggestions actually call."""

    def __init__(self, unknown_words, cands=None, freq=None):
        self._unknown = set(unknown_words)
        self._cands = cands or {}
        self.word_frequency = _FakeFreq(freq or {})

    def unknown(self, words):
        return [w for w in words if w.lower() in self._unknown]

    def candidates(self, word):
        return self._cands.get(word.lower())


class _FakeW:
    def __init__(self, eng, allow=None):
        self.settings = {"spellcheck_words": allow or []}
        self._eng = eng


class _Stub:
    """Just enough of Api to call the unbound methods."""

    def __init__(self, eng, allow=None):
        self.w = _FakeW(eng, allow)
        # B10 made spell_add_word marshal through Api._call, because pywebview invokes Api on its
        # OWN worker thread while the pump thread reads the same settings dict. The suite called
        # the method directly and died with AttributeError: '_Stub' has no attribute '_call'.
        # Recording the hop rather than stubbing it out keeps this the only net on B10: a stub that
        # silently accepted either shape would let the unmarshalled version come back.
        self.calls = []

    def _call(self, fn, *a, **kw):
        self.calls.append(fn)
        return fn(*a)

    def _spell_engine(self):
        return self.w._eng

    spell_at = WMOD.Api.spell_at
    spell_add_word = WMOD.Api.spell_add_word


# Candidates deliberately WORST FIRST: a naive passthrough of checker.candidates()
# would fail the ranking check, which is the point (spell_suggestions sorts by
# real usage frequency, per its own docstring).
eng = _FakeChecker({"teh", "windos"},
                   {"teh": ["teh-", "the"], "windos": ["windows"]},
                   freq={"the": 100000, "teh-": 1})
s = _Stub(eng)

r = s.spell_at("fix teh text", 5)
check("caret inside a bad word returns that word", r.get("word") == "teh", r)
check("with its start/end offsets", (r.get("start"), r.get("end")) == (4, 7), r)
check("candidates are ranked by frequency, not dictionary order",
      r.get("sugg") == ["the", "teh-"], r.get("sugg"))

check("caret on a good word returns nothing", s.spell_at("fix teh text", 0) == {})
check("caret at the very END of the word still counts as on it",
      s.spell_at("teh", 3).get("word") == "teh")
check("empty draft returns nothing", s.spell_at("", 0) == {})
check("offset past the end returns nothing (no IndexError)", s.spell_at("teh", 99) == {})
check("garbage arguments return nothing rather than raising",
      s.spell_at(None, None) == {})
check("a word the user saved is not flagged",
      _Stub(_FakeChecker({"deskpilot"}), ["deskpilot"]).spell_at("deskpilot", 3) == {})
check("engine still loading -> {} (no crash, no wait)", _Stub(None).spell_at("teh", 1) == {})
check("an unknown word with no candidates is reported without them",
      _Stub(_FakeChecker({"zzqx"})).spell_at("zzqx", 1) == {"word": "zzqx", "start": 0,
                                                            "end": 4, "sugg": []})

print("\n=== 2b. this suite writes ONLY inside its sandbox ===")
check("SETTINGS_FILE was redirected before any save",
      str(DP.SETTINGS_FILE).startswith(str(SANDBOX)), DP.SETTINGS_FILE)
check("and the redirect is the module global save_settings actually reads",
      DP.SETTINGS_FILE.name == "deskpilot_settings.json")

before = len(s.w.settings["spellcheck_words"])
added = s.spell_add_word("  phonemizer  ")
check("spell_add_word reports success", added.get("ok") is True, added)
check("and it ran on the UI thread via _call, not on the caller's (B10)",
      len(s.calls) == 1, len(s.calls))
check("it trims what it stores", "phonemizer" in s.w.settings["spellcheck_words"],
      s.w.settings["spellcheck_words"])
check("and the count grew by one", len(s.w.settings["spellcheck_words"]) == before + 1)
check("blank word is refused", s.spell_add_word("   ") == {"ok": False})
check("a refused word never hops threads (the guard is before the marshal)",
      len(s.calls) == 1, len(s.calls))
s.spell_add_word("Phonemizer")
check("re-adding case-insensitively does not duplicate",
      sum(1 for x in s.w.settings["spellcheck_words"]
          if x.lower() == "phonemizer") == 1, s.w.settings["spellcheck_words"])
check("the save landed in the sandbox, not the project root",
      DP.SETTINGS_FILE.is_file() and not (HERE / "deskpilot_settings.json").exists(),
      "root copy exists" if (HERE / "deskpilot_settings.json").exists() else "")

# ─────────────────── 4. engine lifecycle (the hang trap) ───────────────────
print("\n=== 4. engine build is off-thread, bounded, and warmed at startup ===")
seg = WM[WM.find("def _ensure_spell_engine"):WM.find("def _pump_loop")]
check("it never builds on the caller's thread", "threading.Thread" in seg)
check("a failed build is permanent for the session", "_web_spell_failed = True" in seg)
check("and a build in flight is not re-spawned", "_web_spell_building" in seg)
check("missing pyspellchecker is handled, not raised", "app.SpellChecker is None" in seg)
check("distance=1, matching the Tk build's recorded reason", "distance=1" in seg)
check("a swallowed failure is PRINTED, not silent", "spellcheck engine unavailable" in seg)
# Behavioural, not a grep: the toggle check used to sit AFTER the cached-engine return,
# so once the dictionary was warm, turning Spell Check off in Settings did nothing until
# restart. A grep for 'spellcheck_enabled' in the body passes either way - that is the
# vacuous assertion this replaces.
ensure = WMOD.WebApp._ensure_spell_engine


class _EngW:
    def __init__(self, enabled, engine=None):
        self.settings = {"spellcheck_enabled": enabled}
        if engine is not None:
            self._web_spell_engine = engine


check("toggle OFF disables it even after the engine is warm",
      ensure(_EngW(False, object())) is None)
check("toggle ON reuses the warm engine (no rebuild)",
      ensure(_EngW(True, "ENGINE")) == "ENGINE")
# The bug this section exists for: the builder used to run lazily on first use, so
# the FIRST right-click of every session returned nothing. Warm it in _init_ui.
init = WM[WM.find("def _init_ui"):WM.find("def _ensure_spell_engine")]
check("the dictionary is warmed during startup", "self._ensure_spell_engine()" in init)
check("Api no longer owns a second lazy builder",
      WM.count("threading.Thread(target=_build") == 1)

# ─────────────────── 5. page wiring ────────────────────────────────────────
print("\n=== 5. page wiring ===")
CODE = "\n".join(l for l in UI.split("\n")
                 if not l.strip().startswith(("//", "*", "/*")))
check("the menu asks the bridge after it opens",
      re.search(r"if \(inBox\) addSuggestions\(", UI) is not None)
check("it asks about the CARET, not the mouse", "t.selectionStart" in CODE)
check("a bridge without spell_at degrades instead of throwing",
      'typeof a.spell_at !== "function"' in CODE)
check("so does one without spell_add_word",
      'typeof a.spell_add_word !== "function"' in CODE)
check("a stale answer is dropped (token guard)", "mine !== spellToken" in CODE)
check("and an answer for text the user has since edited is dropped",
      "t.value !== value" in CODE)
check("replacing re-verifies the slice before splicing",
      re.search(r"t\.value\.slice\(hit\.start, hit\.end\) !== hit\.word", UI) is not None)
check("replacement uses setRangeText (keeps native undo)",
      "t.setRangeText(word, hit.start, hit.end" in CODE)
check("replacement dispatches input so autosize/send-state update",
      CODE.count('new Event("input", { bubbles: true })') >= 2)
check("the menu is re-clamped after suggestions make it taller",
      re.search(r"place\(lastXY\.x, lastXY\.y\)", UI) is not None)
check("show() and place() are separate so re-clamping is possible",
      re.search(r"function place\(x, y\)", UI) is not None)
check("the menu is NOT focused (that would drop the caret)",
      re.search(r"menu\.firstChild[^\n]*focus", CODE) is None)
check("'Add to dictionary' is offered even with no candidates",
      re.search(r'head\.push\(item\("Add .*to dictionary"', UI) is not None)

# ─────────────────── 6. browser: the async path, waited for ────────────────
if not re.search(r'<textarea id="text"', UI):
    print("\nSKIP browser half - composer markup not found")
else:
    import _browser as B
    if not B.browser_available():
        print("\nSKIP browser half - no Chromium on this box")
    else:
        def stub(resp):
            """A recording bridge stub. `resp` is the JS spell_at resolves to."""
            return """
            window.__added = [];
            window.__spellCalls = [];
            window.pywebview = {api: {
              copy_text: (t) => ({ok: true}),
              paste_text: () => Promise.resolve({text: "P"}),
              spell_at: (text, off) => {
                window.__spellCalls.push([text, off]);
                return Promise.resolve(""" + resp + """);
              },
              spell_add_word: (w) => { window.__added.push(w);
                                       return Promise.resolve({ok: true, count: 1}); },
            }};
            """

        # Poll for the promise to land. A synchronous read here is the trap the
        # whole async design exists to avoid, so this helper is the test's spine.
        OPEN = """
          const menu = document.getElementById('ctxm');
          const ta = document.getElementById('text');
          ta.value = VALUE;
          ta.focus(); ta.setSelectionRange(CARET, CARET);
          ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true,
                                                          clientX: 40, clientY: 60}));
        """

        def open_and_wait(value, caret, want, resp, extra="", settle=0):
            """Open the menu, then wait for the bridge round-trip to LAND.

            Polling only on button count is vacuous for the NEGATIVE cases: the
            four clipboard buttons exist before spell_at resolves, so "nothing
            was added" would pass even if the answer never arrived. So the wait
            keys on __spellCalls (the call was made) plus a settle window for
            the .then() to run.
            """
            js = ("var VALUE = %s; var CARET = %d;\n" % (repr(value), caret)
                  + OPEN
                  + "return new Promise((resolve) => {\n"
                  + "  const t0 = Date.now();\n"
                  + "  (function tick() {\n"
                  + "    const asked = window.__spellCalls.length >= 1;\n"
                  + "    const enough = menu.querySelectorAll('button').length >= %d;\n" % want
                  + "    if ((asked && enough) || Date.now() - t0 > 2500) {\n"
                  + "      setTimeout(resolve, %d);\n" % settle
                  + "      return;\n"
                  + "    }\n"
                  + "    setTimeout(tick, 20);\n"
                  + "  })();\n"
                  + "}).then(() => {" + extra + "});\n")
            return B.run_html(B.shell_doc(), stub(resp) + js)

        LABELS = ("const b = Array.from(menu.querySelectorAll('button'));\n"
                  "return {labels: b.map(x => x.textContent),\n"
                  "        hidden: menu.classList.contains('hidden'),\n"
                  "        calls: window.__spellCalls,\n"
                  "        seps: menu.querySelectorAll('div').length};")

        print("\n=== 6. browser: suggestions appear ABOVE the clipboard items ===")
        r = open_and_wait("fix teh text", 5, 6,
                          "{word: 'teh', start: 4, end: 7, sugg: ['the', 'tech']}",
                          LABELS, settle=60)
        check("the menu is open", r.get("hidden") is False, repr(r)[:300])
        check("the bridge was asked about the caret offset",
              r.get("calls") == [["fix teh text", 5]], r.get("calls"))
        check("suggestions render above Cut/Copy/Paste/Select all",
              (r.get("labels") or [])[:6] == ["the", "tech",
                                              "Add \u201Cteh\u201D to dictionary",
                                              "Cut", "Copy", "Paste"], r.get("labels"))
        check("rank order is preserved (not reversed by the prepend)",
              (r.get("labels") or [None])[0] == "the", r.get("labels"))
        check("a separator divides suggestions from clipboard items",
              (r.get("seps") or 0) >= 1, r.get("seps"))

        print("\n=== 7. browser: clicking a suggestion replaces ONLY that word ===")
        r2 = open_and_wait("fix teh text", 5, 6,
                           "{word: 'teh', start: 4, end: 7, sugg: ['the', 'tech']}",
                           """
          const btn = Array.from(menu.querySelectorAll('button'))
                            .find((x) => x.textContent === 'the');
          if (!btn) return {err: 'no suggestion button',
                            labels: Array.from(menu.querySelectorAll('button'))
                                         .map((x) => x.textContent)};
          btn.click();
          return {value: ta.value, hidden: menu.classList.contains('hidden'),
                  caret: ta.selectionStart};""")
        check("only the flagged word changed", r2.get("value") == "fix the text", r2)
        check("the menu closed after the fix", r2.get("hidden") is True, r2)
        check("caret sits just after the replacement", r2.get("caret") == 7, r2)

        print("\n=== 8. browser: Add to dictionary reaches the bridge ===")
        r3 = open_and_wait("fix teh text", 5, 5,
                           "{word: 'teh', start: 4, end: 7, sugg: []}",
                           """
          const btn = Array.from(menu.querySelectorAll('button'))
                            .find((x) => x.textContent.indexOf('dictionary') >= 0);
          if (!btn) return {err: 'no add button',
                            labels: Array.from(menu.querySelectorAll('button'))
                                         .map((x) => x.textContent)};
          btn.click();
          return new Promise((res) => setTimeout(() => res({
              added: window.__added, value: ta.value}), 80));""")
        check("it sent the flagged word, not the whole draft",
              r3.get("added") == ["teh"], r3)
        check("and it did NOT rewrite the text", r3.get("value") == "fix teh text", r3)
        check("with no candidates, 'Add to dictionary' is still offered",
              "err" not in r3, r3)

        print("\n=== 9. browser: a clean word adds nothing to the menu ===")
        r4 = open_and_wait("fix the text", 5, 4, "{}", LABELS, settle=150)
        check("the bridge was still asked (the decision stays server-side)",
              len(r4.get("calls") or []) == 1, r4.get("calls"))
        check("but nothing was added",
              r4.get("labels") == ["Cut", "Copy", "Paste", "Select all"], r4.get("labels"))

        print("\n=== 10. browser: an OLD bridge without spell_at still works ===")
        OLD = """
        window.pywebview = {api: {
          copy_text: (t) => ({ok: true}),
          paste_text: () => Promise.resolve({text: "P"}),
        }};
        """
        r5 = B.run_html(B.shell_doc(), OLD + """
          const menu = document.getElementById('ctxm');
          const ta = document.getElementById('text');
          ta.value = 'fix teh text';
          ta.focus(); ta.setSelectionRange(5, 5);
          let threw = null;
          try {
            ta.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true,
                                                            cancelable: true,
                                                            clientX: 40, clientY: 60}));
          } catch (e) { threw = String(e); }
          return new Promise((res) => setTimeout(() => res({
              threw: threw, hidden: menu.classList.contains('hidden'),
              labels: Array.from(menu.querySelectorAll('button'))
                           .map((x) => x.textContent)}), 150));
        """)
        check("no exception escapes the listener", not r5.get("threw"), r5.get("threw"))
        check("the clipboard menu still opens", r5.get("hidden") is False, repr(r5)[:200])
        check("with exactly the four original items",
              r5.get("labels") == ["Cut", "Copy", "Paste", "Select all"], r5.get("labels"))

_sandbox_failed[0] = bool(fail)      # before the exit, so the atexit handler sees the verdict
print("\n%d passed, %d failed" % (ok, len(fail)))
if fail:
    print("FAILED: " + ", ".join(fail))
sys.exit(1 if fail else 0)
