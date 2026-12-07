# -*- coding: utf-8 -*-
r"""load_settings() must survive a non-dict tool_permissions, forever.

WHY THIS SUITE EXISTS. The web build crashed on launch with:

    File "deskpilot.py", line 4421, in load_settings
        tp.setdefault(name, DEFAULT_PERMS[name])
    AttributeError: 'str' object has no attribute 'setdefault'

The cause was NOT a corrupt file. Two shapes of `tool_permissions` exist in the wild:
the dict the app stores now, and the bare string ("ask"/"always"/"off") written by the
older global permission dropdown. A bare string is TRUTHY, so `s.get(...) or {}` handed
the string straight to `.setdefault()` and killed the whole app at startup.

This is the general lesson: a self-healing loader that assumes the current shape will
crash on any historical shape. Every value a loader touches needs a type check, not a
`or default`, and the fallback must be the app's own valid vocabulary.

The parent app (the live tree's own copy of this file) carried the same `or {}` line for
months after this was fixed here, and was fixed in its own right at v1.2.35 (2026-11-11)
with the same coercion, kept byte-identical so the two trees cannot drift. Before that it
had never crashed only because its live store happened to hold a dict - one legacy file
would have taken it down. The point worth keeping: A BUG FIXED IN ONE COPY OF A
DUPLICATED FILE IS STILL A BUG. Verify the sibling; do not assume the fix propagated.
"""
import io
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app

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


tmp = Path(tempfile.mkdtemp(prefix="permload_"))
store = tmp / "deskpilot_settings.json"
app.SETTINGS_FILE = store
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp

def load_with(value):
    """Write a settings file containing `value` as tool_permissions, then load it."""
    seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
    seed["tool_permissions"] = value
    store.write_text(json.dumps(seed), encoding="utf-8")
    return app.load_settings()["tool_permissions"]

print("=== 1. the exact crash that killed the web build ===")
for legacy in app.PERM_CYCLE:
    try:
        tp = load_with(legacy)
        ok = True
    except Exception as e:                      # noqa: BLE001 - we are testing crashes
        tp, ok = None, False
        print("   crashed with %s: %s" % (type(e).__name__, e))
    check("legacy string %r loads without raising" % legacy, ok)
    if ok:
        check("legacy %r expands to that level for every tool" % legacy,
              set(tp.values()) == {legacy}, Counter(tp.values()))
        check("legacy %r covers every default tool" % legacy,
              set(tp) == set(app.DEFAULT_PERMS), len(tp))

print("\n=== 2. the dict shape keeps working (no regression) ===")
good = dict(app.DEFAULT_PERMS)
good["run_shell"] = "off"
tp = load_with(good)
check("dict passes through with its values intact",
      tp.get("run_shell") == "off" and tp.get("fetch_url") == app.DEFAULT_PERMS["fetch_url"])
check("dict result is a dict, not a copy of DEFAULT_PERMS",
      isinstance(tp, dict) and tp == {k: v for k, v in good.items()})

print("\n=== 3. hostile / historical junk must not crash or poison the vocabulary ===")
for bad in ("bogus", "", 42, None, [], ["x"], {"run_shell": "nonsense"},
            {"run_shell": None}, {"run_shell": 5}, True, 3.5):
    try:
        tp = load_with(bad)
        check("bad value %r loads" % (bad,), True)
        check("bad value %r yields only valid levels" % (bad,),
              set(tp.values()) <= set(app.PERM_CYCLE), Counter(tp.values()))
        check("bad value %r still covers every default tool" % (bad,),
              set(tp) == set(app.DEFAULT_PERMS), len(tp))
    except Exception as e:                      # noqa: BLE001
        check("bad value %r loads" % (bad,), False, "%s: %s" % (type(e).__name__, e))

print("\n=== 4. partial dicts are completed from DEFAULT_PERMS, not defaulted to ask ===")
partial = {"run_shell": "off"}
tp = load_with(partial)
check("explicit level survives completion", tp.get("run_shell") == "off")
check("missing tools get their own DEFAULT_PERMS level",
      tp.get("fetch_url") == app.DEFAULT_PERMS["fetch_url"], tp.get("fetch_url"))
check("completion did not flatten everything to one level",
      len(set(tp.values())) > 1, Counter(tp.values()))

print("\n=== 5. no settings file at all still loads defaults ===")
store.unlink(missing_ok=True)
tp = app.load_settings()["tool_permissions"]
check("missing file yields full default map",
      tp == dict(app.DEFAULT_PERMS), Counter(tp.values()))

print("\n=== 6. the fixed code must not still contain the `or {}` footgun ===")
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
check("no `tp = s.get(\"tool_permissions\") or {}` remains",
      'tp = s.get("tool_permissions") or {}' not in src)
check("a type check guards the value",
      'isinstance(raw_tp, dict)' in src and 'isinstance(raw_tp, str)' in src)

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
