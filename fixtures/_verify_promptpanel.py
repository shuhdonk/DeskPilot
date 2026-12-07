# -*- coding: utf-8 -*-
"""Prompt panel backend: persona round-trip, block offsets, cap, toggle interaction.

Runs the REAL bridge against an isolated data dir. Isolation is by A.DATA_DIR, NOT
A.SYSTEMPROMPT_FILE - system_prompt_file() resolves `base = DATA_DIR if DATA_DIR is not None
else resolve_data_dir()`, so setting a SYSTEMPROMPT_FILE global does nothing (that attribute
does not even exist; the constant is SYSTEMPROMPT_NAME). A wrong guess here would have written
the owner's live prompt file, so the final check asserts the live file's bytes never changed.

The owner's custom_system_prompt_enabled is False, which means sync_system_prompt() correctly
refuses to inject the persona. The first version of this suite assumed enabled=True and reported
seven false failures, so both states are now exercised explicitly."""
import atexit
import io, sys, os, re, json, shutil, pathlib, tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS %s" % name)
    else:
        fail += 1; print("FAIL %s %s" % (name, extra))


live = pathlib.Path(os.path.expandvars(r"%LOCALAPPDATA%\Deskpilot"))
live_before = (live / "SYSTEMPROMPT.md").read_bytes()
live_settings_before = (live / "deskpilot_settings.json").read_bytes()

tmp = pathlib.Path(tempfile.mkdtemp(prefix="pnlverify_"))
# The suite's own verdict. True until the final line proves otherwise, so an early
# sys.exit() or a crash keeps the profile: sys.exitstatus is NOT set while atexit handlers
# run (measured on all four exit paths), so a handler cannot infer success from it.
_profile_failed = [True]

def _cleanup_profile() -> None:
    """Delete this run's throwaway profile on success; keep it on failure, bounded.

    These dirs used to be left behind on EVERY run, so panel_ accumulated hundreds of copies of
    the live chat store in %TEMP% - 30 GB, on a drive that has twice filled up mid-session
    and reported it as an unrelated broken control. Green runs are the volume, so green runs
    clean up. A failure keeps the profile because it IS the evidence, but only the newest
    3: a suite that fails every run in some environment would otherwise leak one dir per run
    and re-create the bug this function exists to fix. ignore_errors because a child process
    can still hold files on Windows.
    """
    if not _profile_failed[0]:
        shutil.rmtree(tmp, ignore_errors=True)
        return
    print("profile kept for inspection: %s" % tmp)
    base = tmp.parent
    kin = sorted((p for p in base.iterdir()
                  if p.name.startswith("pnlverify_") and p.is_dir()),
                 key=lambda p: p.stat().st_mtime, reverse=True)[3:]
    for stale in kin:
        shutil.rmtree(stale, ignore_errors=True)


atexit.register(_cleanup_profile)


for n in ("deskpilot_settings.json", "SYSTEMPROMPT.md"):
    if (live / n).is_file():
        shutil.copy2(live / n, tmp / n)

import deskpilot as A
A.SETTINGS_FILE = tmp / "deskpilot_settings.json"
A.CHATS_FILE = tmp / "chats.json"
A.DATA_DIR = tmp                      # <-- this is what system_prompt_file() actually reads
A.GEN_DIR = tmp / "generated_images"
assert str(A.DATA_DIR) == str(tmp) and str(A.system_prompt_file()).startswith(str(tmp)), \
    "isolation failed: prompt path resolves to %s" % A.system_prompt_file()
print("prompt path under test:", A.system_prompt_file())

settings = A.load_settings()
real_persona = str(settings.get("custom_system_prompt") or "")
print("live persona: %d chars, enabled=%r"
      % (len(real_persona), settings.get("custom_system_prompt_enabled")))

import importlib.util
sys.path.insert(0, str(pathlib.Path("next").resolve()))
spec = importlib.util.spec_from_file_location("sw", "next/settings_window.py")
sw = importlib.util.module_from_spec(spec)
sys.modules["sw"] = sw
spec.loader.exec_module(sw)
sw.app = A
bridge_cls = next(getattr(sw, n) for n in dir(sw)
                  if isinstance(getattr(sw, n), type) and hasattr(getattr(sw, n), "prompt_get"))
api = bridge_cls(None, settings, A.SETTINGS_FILE)

# ── 1. prompt_get publishes what the panel needs ────────────────────────────
g = api.prompt_get()
check("prompt_get ok", g.get("ok") is True, str(g.get("message"))[:120])
for key in ("persona", "persona_in_file", "sent_blocks", "sent", "size", "cap", "enabled"):
    check("prompt_get exposes %r" % key, key in g, sorted(g)[:20])
check("persona echoes the SETTING value", g["persona"] == real_persona)
check("enabled reflects the stored flag",
      g["enabled"] == bool(settings.get("custom_system_prompt_enabled", True)))

# ── 2. block offsets come from the app's own scanner ────────────────────────
sent = g["sent"]
spans = A._sp_managed_spans(sent)
check("sent_blocks == _sp_managed_spans",
      [(b["kind"], b["start"], b["end"]) for b in g["sent_blocks"]] == list(spans))
check("spans ordered, non-overlapping, in range",
      all(0 <= b["start"] < b["end"] <= len(sent) for b in g["sent_blocks"]) and
      all(g["sent_blocks"][i]["end"] <= g["sent_blocks"][i + 1]["start"]
          for i in range(len(g["sent_blocks"]) - 1)))
check("spans slice to real marker-delimited blocks",
      all("<!--dp:" in sent[b["start"]:b["end"]] for b in g["sent_blocks"]))
check("as-sent currently has NO persona (flag is off)", "persona" not in
      [b["kind"] for b in g["sent_blocks"]])

# ── 3. DISABLED state: saving the persona must NOT inject it ────────────────
MARK = "VERIFY-PERSONA-MARKER-42"
r = api.prompt_persona_save(real_persona + "\n\n" + MARK)
check("persona save ok while disabled", r.get("ok") is True, str(r.get("message"))[:140])
check("setting written to disk", MARK in str(
      json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
      .get("custom_system_prompt") or ""))
check("NOT injected into the file while disabled",
      MARK not in (tmp / "SYSTEMPROMPT.md").read_text(encoding="utf-8", errors="replace"))
check("NOT in as-sent while disabled", MARK not in r.get("sent", ""))
check("persona_in_file false while disabled", r.get("persona_in_file") is False)

# ── 4. ENABLED state: the same text must appear in file AND as-sent ─────────
on = api.prompt_toggle(True)
check("toggle on ok", on.get("ok") is True and on.get("enabled") is True)
check("persona block now IN the file", MARK in on["text"])
check("persona block now in as-sent", MARK in on["sent"])
check("persona_in_file true", on.get("persona_in_file") is True)
size_on, blocks_on = on["size"], on["size"]
check("persona shaded as its own block in as-sent",
      any(b["kind"] == "persona" for b in on["sent_blocks"]), str(on["sent_blocks"])[:120])
check("persona block sits at the END of the prompt",
      on["sent_blocks"] and on["sent_blocks"][-1]["kind"] == "persona",
      str([b["kind"] for b in on["sent_blocks"]]))

# ── 5. toggling off must produce a MEASURABLE delta (the 'nothing happened' bug) ─
off = api.prompt_toggle(False)
check("toggle off ok", off.get("ok") is True and off.get("enabled") is False)
check("toggle off REMOVES the block from the file", MARK not in off["text"])
check("file shrank by a real amount", off["size"] < size_on, "%d -> %d" % (size_on, off["size"]))
check("delta is large enough to report honestly", size_on - off["size"] > 100,
      "only %d chars" % (size_on - off["size"]))
check("text KEPT, not discarded", MARK in str(
      json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
      .get("custom_system_prompt") or ""))
back = api.prompt_toggle(True)
check("toggling back restores the exact size", back["size"] == size_on,
      "%d vs %d" % (back["size"], size_on))

# ── 6. cap mirrors the Tk field; blank is legitimate ────────────────────────
cap = int(getattr(A, "CUSTOM_PROMPT_MAX", 0) or 0)
print("CUSTOM_PROMPT_MAX =", cap)
if cap:
    big = api.prompt_persona_save("x" * (cap + 10))
    check("oversized persona refused", big.get("ok") is False, str(big)[:120])
    check("refusal names the limit", str(cap) in str(big.get("message")), str(big)[:120])
    check("refusal left the store untouched", MARK in str(
          json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
          .get("custom_system_prompt") or ""))
blank = api.prompt_persona_save("")
check("blank persona accepted", blank.get("ok") is True, str(blank)[:120])
check("blank persona leaves no persona block in the file", MARK not in blank["text"])

# ── 7. restore the owner's real persona + original flag ─────────────────────
api.prompt_persona_save(real_persona)
api.prompt_toggle(bool(settings.get("custom_system_prompt_enabled", True)))
final = api.prompt_get()
check("final persona == live persona", final["persona"] == real_persona)
check("final enabled == live enabled",
      final["enabled"] == bool(settings.get("custom_system_prompt_enabled", True)))

# ── 8. the live profile must be byte-identical to before this run ───────────
check("LIVE SYSTEMPROMPT.md untouched", (live / "SYSTEMPROMPT.md").read_bytes() == live_before)
check("LIVE settings untouched", (live / "deskpilot_settings.json").read_bytes() == live_settings_before)

print("\n%s  %d passed, %d failed" % ("PROMPT PANEL BACKEND OK" if not fail else "FAILURES",
                                      ok, fail))
# Nothing failed, so the profile is disposable.
_profile_failed[0] = bool(fail)

sys.exit(1 if fail else 0)
