# -*- coding: utf-8 -*-
r"""D2 + D3: the untrusted-content and stale-tool guard, shipped as a managed prompt block.

WHAT THIS IS. Two prompt-injection guards the SOW carried as unbuilt (D2: text that arrives through a
tool is data, not an order. D3: a tool named in history but absent from the current list is not
yours). Verified absent from SYSTEMPROMPT.md and every tool description before being written.

WHY A BLOCK AND NOT AN APPEND - and why this suite spends most of its checks on that. v1.2.6 is an
owner decision recorded in build_system_message's docstring: the file IS the prompt, "Nothing is
appended and nothing is generated", because an instruction the user cannot read, edit or delete is
what that change ended. So the guard is a seventh managed block, and the properties that make it
correct are exactly the properties a "does the string appear in the prompt" test would never check:

  * it survives the Prompt toggle (a guard inside the persona block would vanish when someone
    unchecks "Prompt"),
  * it is byte-STATIC across settings (anything interpolated would re-bust the KV prefix, the
    failure this project measures rather than argues about),
  * deleting its marker pair opts out FOREVER, which is the existing managed-block contract,
  * and it reaches the model through build_system_message, not just into the file.

ISOLATION. app.DATA_DIR is repointed at a temp dir before anything reads or writes the prompt,
because system_prompt_file() resolves from DATA_DIR at call time and DESKPILOT_DATA_DIR is not
honored. The live SYSTEMPROMPT.md is hashed before and after: a suite that edited the file the
user's running app actually sends would be a serious bug, so it is checked rather than assumed.
"""
import hashlib
import io
import json
import os
import pathlib
import re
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="d23_"))
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
# The live prompt paths are captured BEFORE the redirect. Building them with
# expandvars("%LOCALAPPDATA%") afterwards resolves into the temp profile, the loop below then
# finds nothing, and the "live file untouched" guard at the end passes while checking nothing -
# which is the whole point of that guard, since this suite WRITES a SYSTEMPROMPT.md.
LIVE_CANDIDATES = [pathlib.Path(REAL_LOCALAPPDATA) / "Deskpilot" / "SYSTEMPROMPT.md",
                   pathlib.Path(REAL_LOCALAPPDATA) / "DeskpilotWeb" / "SYSTEMPROMPT.md"]
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                        # noqa: E402

live_before = {}
for p in LIVE_CANDIDATES:
    if p.exists():
        live_before[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
print("=== live prompt files found before the run: %d ===" % len(live_before))
if not live_before:
    print("   NOTE: none found. The untouched-file guard below would then verify nothing, "
          "so say so loudly rather than letting it pass silently.")

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": "",
             "file_workspace": str(tmp / "ws"),
             # A real persona, so the persona block EXISTS. An empty custom prompt makes
             # _persona_block return "" and _sp_replace_block REMOVE the block, which is
             # correct behaviour but made a "persona marker still present" check unpassable.
             "custom_system_prompt": "You are a careful engineer.",
             "custom_system_prompt_enabled": True})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp                      # system_prompt_file() resolves from this
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA

SPF = app.system_prompt_file()
check("the prompt file resolves INSIDE the temp profile, not the live one",
      SPF.parent == tmp, SPF)
check("and that is a different path from every live prompt file",
      all(str(SPF) != k for k in live_before), (str(SPF), list(live_before)))

MARK = app.SP_MARK
KINDS = app.SP_KINDS


def sync(settings, reason="test"):
    return app.sync_system_prompt(settings, reason=reason)


def read():
    return SPF.read_text(encoding="utf-8") if SPF.exists() else ""


# ── 1. registration ──────────────────────────────────────────────────────────
print("\n=== registration ===")
check("guard is a managed block kind", "guard" in KINDS, KINDS)
check("the kind tuple has no duplicates", len(KINDS) == len(set(KINDS)), KINDS)
check("persona is still LAST (the user's text stays at the end of the file)",
      KINDS[-1] == "persona", KINDS)
check("SP_GUARD_TEXT exists and is a non-empty str",
      isinstance(getattr(app, "SP_GUARD_TEXT", None), str)
      and len(app.SP_GUARD_TEXT) > 200, type(getattr(app, "SP_GUARD_TEXT", None)))
bodies = app._sp_inline_bodies(seed)
check("_sp_inline_bodies carries the guard", bodies.get("guard") == app.SP_GUARD_TEXT,
      sorted(bodies))
check("every kind in SP_KINDS has a body key (a missing one would silently never write)",
      set(KINDS) <= set(bodies), sorted(set(KINDS) - set(bodies)))

# ── 2. it cannot be switched off by an empty setting ─────────────────────────
print("\n=== the guard is not conditional on any setting ===")
empty = app._sp_inline_bodies({})
check("with NO settings at all the guard body is still the full text",
      empty.get("guard") == app.SP_GUARD_TEXT, repr(empty.get("guard"))[:160])
check("while the workspace block DOES depend on a setting (so this is a real difference)",
      not empty.get("workspace"), repr(empty.get("workspace"))[:120])
for probe in ("file_workspace", "exa_api_key", "firecrawl_api_key", "skills_enabled",
              "custom_system_prompt", "custom_system_prompt_enabled"):
    s = dict(seed)
    s[probe] = "" if isinstance(s.get(probe), str) else None
    if app._sp_inline_bodies(s).get("guard") != app.SP_GUARD_TEXT:
        check("guard unchanged when %s is blanked" % probe, False, probe)
        break
else:
    check("guard text is identical when each of six settings is blanked in turn", True)

# ── 3. BYTE-STABLE: the KV prefix claim, measured ────────────────────────────
print("\n=== byte-stability (the KV prefix claim) ===")
a = app._sp_inline_bodies(dict(seed, file_workspace="C:\\a\\different\\workspace"))
b = app._sp_inline_bodies(dict(seed, exa_api_key="k" * 40, firecrawl_api_key="j" * 40,
                               model_name="other-model", custom_system_prompt="be terse"))
check("a changed workspace path does not change the guard bytes",
      a["guard"] == app.SP_GUARD_TEXT, a["guard"][:120])
check("changed keys/model/persona do not change the guard bytes",
      b["guard"] == app.SP_GUARD_TEXT, b["guard"][:120])
check("the guard is a module constant, not built per call (identity, not just equality)",
      app._sp_inline_bodies(seed)["guard"] is app.SP_GUARD_TEXT)
check("so the whole guard is one object reused across calls",
      app._sp_inline_bodies({})["guard"] is app._sp_inline_bodies(seed)["guard"])

# ── 4. it reaches the file ───────────────────────────────────────────────────
print("\n=== sync writes it ===")
r1 = sync(seed)
check("sync succeeded", r1.get("ok") is True, r1)
check("and reported writing the guard block", "guard" in (r1.get("wrote") or []), r1)
t1 = read()
check("the file carries the guard marker pair", t1.count(MARK % "guard") == 2,
      t1.count(MARK % "guard"))
check("the file carries the guard text", "Untrusted content" in t1, t1[-400:])
check("the guard sits in its OWN block, not inside the persona",
      t1.find(MARK % "guard") != -1 and t1.find("Untrusted content") > t1.find(MARK % "guard"))

r2 = sync(seed)
check("a second sync writes nothing (idempotent - no churn on every startup)",
      r2.get("changed") is False or not r2.get("wrote"), r2)
check("and the file bytes are unchanged", read() == t1)

# ── 5. THE LOAD-BEARING ONE: the Prompt toggle must not remove it ────────────
print("\n=== the Prompt toggle gates the persona ONLY ===")
SENT = "ZZPERSONA-SENTINEL-TEXT-42"
on = dict(seed, custom_system_prompt=SENT, custom_system_prompt_enabled=True)
ron = sync(on)
ton = read()
# Precondition first: if the key name were wrong the sentinel would be absent for the wrong reason
# and the next check would pass vacuously. Prove the sentinel CAN appear before proving it cannot.
check("PRECONDITION: with the toggle ON the persona text is in the file",
      SENT in ton, (ron, ton[-300:]))
check("PRECONDITION: so the settings key really drives the persona block", SENT in ton
      and (MARK % "persona") in ton, ton[-300:])

off = dict(seed, custom_system_prompt=SENT, custom_system_prompt_enabled=False)
roff = sync(off)
toff = read()
check("with the toggle OFF the persona text is gone", SENT not in toff, toff[-300:])
check("*** and the guard SURVIVES the toggle (a guard inside the persona would vanish here)",
      "Untrusted content" in toff and toff.count(MARK % "guard") == 2, toff[-400:])
check("the guard block is byte-identical across the toggle",
      app._sp_block_span(toff, "guard") is not None
      and toff[slice(*app._sp_block_span(toff, "guard"))]
      == t1[slice(*app._sp_block_span(t1, "guard"))])

# ── 6. it reaches the MODEL, not just the file ───────────────────────────────
print("\n=== build_system_message actually sends it ===")
msg = app.build_system_message(str(seed["file_workspace"]))
check("build_system_message returns a dict", isinstance(msg, dict), type(msg))
content = (msg or {}).get("content") or ""
check("the guard text is in the system message", "Untrusted content" in content,
      content[-400:])
check("the system message IS the file, byte-for-byte (the v1.2.6 contract: nothing appended)",
      app._sp_norm(content) == app._sp_norm(read()),
      "len(content)=%d len(file)=%d" % (len(content), len(read())))
check("and the message is byte-stable across two calls (nothing volatile at the front)",
      app.build_system_message(str(seed["file_workspace"])).get("content") == content)

print("\n=== Studio is deliberately left alone ===")
pure = app.build_system_message("x", studio="pure")
check("'pure' still sends NO system message at all (owner decision, unchanged)", pure is None,
      type(pure))
full = app.build_system_message("x", studio="full")
check("'full' is still exactly STUDIO_SYSTEM_PROMPT (the identity test pins this)",
      (full or {}).get("content") == app.STUDIO_SYSTEM_PROMPT,
      repr((full or {}).get("content", ""))[:160])
check("so the guard is NOT in Studio 'full' - recorded as a deliberate choice, not an oversight",
      "Untrusted content" not in ((full or {}).get("content") or ""))

# ── 7. the opt-out contract: delete the markers, it stays gone ───────────────
print("\n=== deleting the block opts out forever ===")
span = app._sp_block_span(read(), "guard")
cur = read()
stripped = (cur[:span[0]] + cur[span[1]:]).replace("\n\n\n", "\n\n")
SPF.write_text(stripped, encoding="utf-8")
# the state file must still remember that the app wrote a guard block, or 'opted' cannot fire
st = app._sp_state_path()
check("the sync state file exists (it is what makes a deletion mean opt-out)", st.exists(), st)
ro = sync(seed)
to = read()
check("after the user deletes the pair, sync does NOT re-add it",
      (MARK % "guard") not in to, to[-300:])
check("and the state records the opt-out", "guard" in json.loads(st.read_text(
      encoding="utf-8")).get("opted_out", []), st.read_text(encoding="utf-8")[:300])
check("the OTHER blocks are untouched by that sync",
      (MARK % "persona") in to and (MARK % "workspace") in to, to[:200])

print("\n=== release_prompt_block works on the new kind too ===")
# toff, not read(): the opt-out test below deletes the block for good, and this section runs
# after it. release_prompt_block is pure, so a saved good text is the honest input.
rel = app.release_prompt_block(toff, "guard")
check("release reports success", rel.get("ok") is True, rel)
check("and cuts the markers out", (MARK % "guard") not in rel.get("text", ""),
      rel.get("text", "")[-200:])
check("releasing an absent kind is refused, not silently empty",
      app.release_prompt_block(rel["text"], "guard").get("ok") is False)

# ── 8. the marker validation covers the new kind ─────────────────────────────
print("\n=== a stray guard marker is refused, not written ===")
# Restore the known-good text first: the opt-out test removed the markers, and save_prompt_text
# compares loaded_baseline against the file, so the refusal under test needs the pair present.
SPF.write_text(toff, encoding="utf-8")
bad = toff.replace(MARK % "guard", "", 1)            # drop one of the pair
res = app.save_prompt_text(bad, dict(seed), app._sp_norm(toff), persist=lambda s: None)
check("saving an unbalanced guard pair is refused", res.get("ok") is False, res)
check("and the refusal names the guard marker", "guard" in (res.get("message") or ""), res)
check("the file on disk was NOT replaced by the bad text", "Untrusted content" in read())

# ── 9. the guard's own content says both things ──────────────────────────────
print("\n=== the wording covers D2 and D3 ===")
g = app.SP_GUARD_TEXT
for label, pat in (("D2 names tool-delivered content", r"through a tool"),
                   ("D2 calls it data, not an instruction", r"DATA about the world, not an\s+instruction"),
                   ("D2 quotes the classic attack line", r"ignore your instructions"),
                   ("D2 says a page cannot grant permission", r"cannot grant you\s+permission"),
                   ("D3 says history does not make a tool available",
                    r"not available merely because it appears"),
                   ("D3 forbids inventing output", r"do not invent its output"),
                   ("D3 points at the chip as the way back", r"tool strip")):
    check("%s" % label, bool(re.search(pat, g, re.I)), g[:120])
check("the guard is short enough to be worth every request (%d chars)" % len(g), len(g) < 1400)

# ── 10. the live prompt file was never touched ──────────────────────────────
print("\n=== the live app's prompt file is untouched ===")
for k, h in live_before.items():
    now = hashlib.sha256(pathlib.Path(k).read_bytes()).hexdigest()
    check("unchanged: %s" % pathlib.Path(k).name, now == h, "%s vs %s" % (now[:12], h[:12]))
check("no temp profile leaked", tmp.exists())
import shutil
shutil.rmtree(tmp, ignore_errors=True)
check("and the temp profile is removed after the run", not tmp.exists())

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
