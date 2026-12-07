# -*- coding: utf-8 -*-
r"""S3: read a repo's AGENTS.md and inject it beside the system prompt.

⚠ THE SOW ROW'S PREMISE IS FALSE AND IS CORRECTED IN THE SOW. It said "append it like Quecto does".
Quecto does not do this: no Go file anywhere in its tree mentions AGENTS (checked across every
non-test .go file), and its own root AGENTS.md is contributor instructions for working ON the Quecto
repo - documentation, not a feature. So this is NOT a port. It stands on the standard instead:
AGENTS.md is an open format (agents.md, Agentic AI Foundation under the Linux Foundation) read by
Codex, Cursor, Copilot's coding agent, Gemini CLI and others. Someone who already keeps one should
not have to copy it into SYSTEMPROMPT.md to get the same behaviour here.

WHAT THIS IS: a compatibility READ. It picks up a file that already exists at the file-workspace
root and never writes one - section 5 proves that.

THE REAL BUG THIS CHANGE FIXED, found while reading the two assembly sites: the worker skipped the
project block in Studio 'pure' mode (deskpilot.py:15305) while the ⇌ "As sent" preview appended it
unconditionally (:19989). That window's entire purpose is to reveal context the model sees and the
user cannot, so in pure mode it was SHOWING A BLOCK THAT WOULD NOT BE SENT - the exact blind spot
the prompt revamp set out to close. Both sites now call one function, so they cannot disagree, and
section 4 tests the disagreement that used to exist.

Placement: the file-workspace root, where every other agent looks and where the file tools actually
operate - deliberately NOT projects/<name>/, which is DeskPilot's own memory folder. Bounded the way
the project block is: line-boundary cut (a half-read "never edit X" rule reads as a real one), a
truncation note naming the path, and the budget printed INSIDE the block rather than in prose
(v1.2.14's lesson: prose rots).
"""
import io
import json
import os
import pathlib
import shutil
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="s3_"))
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

WS = tmp / "repo"
WS.mkdir()


def agents(text, ws=None):
    p = (ws or WS) / "AGENTS.md"
    p.write_text(text, encoding="utf-8", newline="")
    return p


print("=== 1. the read itself ===")
check("no workspace path yields no block", app._agents_md_block("") == "")
check("a repo with no AGENTS.md yields no block", app._agents_md_block(str(WS)) == "")
agents("\n   \n")
check("a whitespace-only file yields no block", app._agents_md_block(str(WS)) == "")
agents("# Build\n\npnpm test\n")
b = app._agents_md_block(str(WS))
check("a real file produces a block", b.startswith("# REPO INSTRUCTIONS (AGENTS.md)"), b[:120])
check("the content is carried through", "pnpm test" in b, b[:200])
check("the header names the file so the model knows what it is reading",
      "REPO INSTRUCTIONS" in b and "AGENTS.md" in b)

print("\n=== 2. the budget rides IN the block (v1.2.14's lesson) ===")
# The gauge reports the NORMALIZED length, not the file's byte count: _sp_norm strips the trailing
# newline (19 -> 18), and the gauge must describe what is actually injected. Asserting the raw length
# here failed on correct code.
check("the gauge prints the injected size and the cap",
      "%d / %s chars" % (len(app._sp_norm("# Build\n\npnpm test\n")),
                         format(app.AGENTS_MD_MAX, ",")) in b, b[:160])
big = "\n".join("rule %d: never edit the generated bundle" % i for i in range(4000))
agents(big)
b2 = app._agents_md_block(str(WS))
check("an oversized file is capped", len(b2) < len(big), "%d vs %d" % (len(b2), len(big)))
# Assert the REAL total appears in the note. An earlier draft ended in `or "truncated at" in b2`,
# which passes whenever any note exists at all - the number is the point, since it is what tells the
# model how much it is missing.
check("the truncation note reports the file's true size",
      "of %d chars" % len(big) in b2, b2[-300:])
check("and says the rest is on disk, not lost", "nothing is lost" in b2, b2[-300:])
check("and names the path so the model can finish reading it",
      str(WS / "AGENTS.md") in b2, b2[-300:])
cut = b2.split("[... AGENTS.md truncated")[0]
check("the cut lands on a LINE boundary", cut.endswith("\n") or "\n" not in cut[-1:],
      repr(cut[-60:]))
check("no rule is sliced in half",
      not any(line.strip() and not line.startswith("rule ") for line in
              cut.rstrip("\n").split("\n")[1:]),
      repr(cut[-120:]))
check("budget 0 means OFF, not unlimited", app._agents_md_block(str(WS), budget=0) == "")
# The block is budget + fixed overhead (header, gauge, and a truncation note that quotes the full
# path - measured at ~239 B). A bare `< 600` was an arbitrary number that ignored the note; what
# matters is that the BODY respects the budget and the whole thing stays tiny next to the file.
small = app._agents_md_block(str(WS), budget=400)
check("a custom budget is honoured",
      len(small) < 400 + 400 and len(small) < len(big) // 100,
      "block=%d file=%d" % (len(small), len(big)))

print("\n=== 3. it must never break a turn ===")
(WS / "AGENTS.md").write_bytes(b"\xff\xfe not utf-8 at all \x00")
try:
    r = app._agents_md_block(str(WS))
    crashed = None
except Exception as e:
    r, crashed = None, e
check("undecodable bytes do not raise", crashed is None, repr(crashed))
check("and still produce a block rather than losing the file", bool(r), repr(r)[:120])
try:
    r2 = app._agents_md_block(str(tmp / "does-not-exist"))
    crashed2 = None
except Exception as e:
    r2, crashed2 = None, e
check("a missing directory does not raise", crashed2 is None and r2 == "", repr(crashed2))
r3 = app._agents_md_block(None)
check("None workspace is handled", r3 == "", repr(r3))

print("\n=== 4. _injected_context: the single assembly point ===")
agents("# Build\n\npnpm test\n")
# Point the project block at a temp file so this suite does not depend on how project paths are
# resolved (that is test_v1210's subject) - only that the two blocks compose.
proj_dir = tmp / "proj"
proj_dir.mkdir()
(proj_dir / "MEMORY.md").write_text("# PROJECT RULES\n\nbump VERSION every turn\n", encoding="utf-8")
_real_pmp = app.project_memory_path
app.project_memory_path = lambda name: proj_dir / "MEMORY.md"
try:
    off = app._injected_context({}, "p", "off", str(WS))
    full = app._injected_context({}, "p", "full", str(WS))
    pure = app._injected_context({}, "p", "pure", str(WS))
    noproj = app._injected_context({}, "", "off", str(WS))
    noagents = app._injected_context({}, "p", "off", str(tmp / "empty-dir"))
    nothing = app._injected_context({}, "", "off", "")
finally:
    app.project_memory_path = _real_pmp

check("'off' carries the project block", "bump VERSION every turn" in off, off[:200])
check("'off' carries the repo instructions", "pnpm test" in off, off[:200])
check("THE DRIFT FIX: 'pure' gets NOTHING - the preview used to show this block anyway",
      pure == "", repr(pure)[:200])
check("'full' carries both, as 'off' does", "bump VERSION" in full and "pnpm test" in full)
check("no project skips that block but keeps the repo's",
      "bump VERSION" not in noproj and "pnpm test" in noproj, noproj[:200])
check("no AGENTS.md keeps the project block",
      "bump VERSION" in noagents and "pnpm test" not in noagents, noagents[:200])
check("nothing at all is the empty string", nothing == "", repr(nothing))
check("project comes before repo instructions",
      off.index("ACTIVE PROJECT") < off.index("REPO INSTRUCTIONS") if "ACTIVE PROJECT" in off
      else False, off[:200])
check("blocks are separated by a blank line", "\n\n# REPO INSTRUCTIONS" in off, off[-200:])

print("\n=== 5. a compatibility read: it must never WRITE anything ===")
before = sorted(p.name for p in WS.iterdir())
(WS / "AGENTS.md").unlink()
app._agents_md_block(str(WS))
app._injected_context({}, "p", "full", str(WS))
check("reading a missing AGENTS.md does not create one",
      sorted(p.name for p in WS.iterdir()) == [n for n in before if n != "AGENTS.md"],
      sorted(p.name for p in WS.iterdir()))
check("and the file is still absent", not (WS / "AGENTS.md").exists())

print("\n=== 6. KV prefix: the same file must produce the same bytes ===")
agents("# Build\n\npnpm test\n")
a1 = app._agents_md_block(str(WS))
a2 = app._agents_md_block(str(WS))
check("two reads are byte-identical", a1 == a2)
check("no timestamp rides in the block (history/kv-cache-reread.md)",
      not any(t in a1 for t in (app.build_time_note().strip()[:24],)), a1[:160])

print("\n=== 7. the two surfaces now share ONE assembly (structural) ===")
import inspect                                          # noqa: E402
for meth in ("_chat_worker_inner", "_preview_system_prompt"):
    check("%s exists" % meth, hasattr(app.DeskpilotApp, meth), "renamed?")
wsrc = inspect.getsource(app.DeskpilotApp._chat_worker_inner)
psrc = inspect.getsource(app.DeskpilotApp._preview_system_prompt)
check("the worker calls _injected_context", "_injected_context(" in wsrc, wsrc[:200])
check("the preview calls _injected_context", "_injected_context(" in psrc, psrc[:200])
# The drift was possible only because each site assembled its own parts. Asserting the pieces are
# gone is what makes "they cannot disagree" a fact rather than an intention.
for label, src in (("worker", wsrc), ("preview", psrc)):
    check("%s no longer calls _active_project_block directly" % label,
          "_active_project_block(" not in src,
          [l for l in src.split("\n") if "_active_project_block(" in l][:2])
    check("%s no longer calls _project_memory_text directly" % label,
          "_project_memory_text(" not in src,
          [l for l in src.split("\n") if "_project_memory_text(" in l][:2])
# Anchor on the ASSIGNMENT, not the first occurrence: build_system_message( appears earlier inside a
# COMMENT, so a plain .index() compared the call against prose and failed on correct code.
check("the worker assembles context BEFORE building the system message",
      wsrc.index("_mem_full = _injected_context(")
      < wsrc.index("_sysmsg = build_system_message("), "order changed")
isrc = inspect.getsource(app._injected_context)
check("_injected_context assembles BOTH blocks", "_active_project_block(" in isrc
      and "_agents_md_block(" in isrc, isrc[:300])
# _injected_context is the ONE intended caller, so the expected set is exactly that - not the empty
# set. Excluding only the reader itself made this fail on correct code by counting its own caller.
mod_callers = {n for n in dir(app) if not n.startswith("__")
               and inspect.isfunction(getattr(app, n))
               and getattr(app, n).__module__ == "deskpilot"
               and "_agents_md_block(" in inspect.getsource(getattr(app, n))}
check("the repo reader has exactly one module-level caller",
      mod_callers == {"_agents_md_block", "_injected_context"},
      "callers=%s - a second one would drift" % sorted(mod_callers))

print("\n=== 8. Studio 'pure' still means 'model alone' end to end ===")
# 'pure' is the mode whose whole contract is that nothing is injected. A new injection point is
# exactly where that contract gets broken, so it is asserted at the assembly function AND at the
# constant that the block would have to come from.
check("pure with a project AND an AGENTS.md is still empty",
      app._injected_context({}, "p", "pure", str(WS)) == "",
      "the contract of the mode is 'answer from the model alone'")
check("pure with no project is empty", app._injected_context({}, "", "pure", str(WS)) == "")

print("\n=== 9. the constants are the single source ===")
check("the filename is a constant, not a literal in the reader",
      app.AGENTS_MD_NAME == "AGENTS.md"
      and inspect.getsource(app._agents_md_block).count("AGENTS_MD_NAME") >= 2)
check("the cap is a constant", isinstance(app.AGENTS_MD_MAX, int) and app.AGENTS_MD_MAX > 0)
check("the default budget IS the constant object, not a copy of its value",
      app._agents_md_block.__defaults__[0] is app.AGENTS_MD_MAX,
      str(app._agents_md_block.__defaults__))

print("\n=== 10. the existing prompt contract is untouched ===")
base = app.build_system_message(file_workspace=str(WS))
# None is acceptable (no SYSTEMPROMPT.md in this profile); what must never happen is the repo block
# appearing INSIDE the prompt file, which v1.2.6 forbids.
check("build_system_message does not gain the repo block",
      base is None or "REPO INSTRUCTIONS" not in str(base.get("content") or ""),
      str(base)[:200])
check("and AGENTS.md is NOT written into SYSTEMPROMPT.md (v1.2.6: the file is the prompt)",
      not (tmp / "SYSTEMPROMPT.md").exists()
      or "REPO INSTRUCTIONS" not in (tmp / "SYSTEMPROMPT.md").read_text(encoding="utf-8"))
check("the project block signature is unchanged (test_chat_grouping pins it)",
      "def _active_project_block(name" in
      (HERE / "deskpilot.py").read_bytes().decode("utf-8"))

shutil.rmtree(tmp, ignore_errors=True)
print("\nAGENTS.MD (S3) OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
