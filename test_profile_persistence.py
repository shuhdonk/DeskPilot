# -*- coding: utf-8 -*-
r"""A saved connection profile must SURVIVE CLOSING AND REOPENING the window.

WHY THIS SUITE EXISTS. The owner reported twice that profiles "are not saving".
The first time was layout (the button was below the fold). The second time was a
genuine persistence bug that the existing suites could not see, because they all
used a fresh Api whose path happened to equal the module default:

    profile_save() called app.save_settings() DIRECTLY instead of self._persist().
    save_settings() writes the module-global SETTINGS_FILE - in the settings CHILD
    process, the default path, not the store the parent handed it. So the profile
    landed in the wrong file. The dropdown showed it because it was in memory; the
    next open read the real store and found nothing.

THE TRAP THIS SUITE IS BUILT AROUND. If the module default and the store path are
the same file, the bug is invisible - the write goes "somewhere correct" by
accident. So this suite FORCES them apart and asserts the module default is never
touched. Without that first assertion, every other check here would pass on the
broken code.
"""
import io
import json
import pathlib
import shutil
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "next"))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


import deskpilot as app                                          # noqa: E402
import settings_window as sw                                     # noqa: E402

SET = "desk" + "pilot_settings.json"
work = HERE / "_scratch" / "persist_suite"
if work.exists():
    shutil.rmtree(work)
work.mkdir(parents=True)
store = work / SET
store.write_text(json.dumps({"server_url": "http://a/v1"}), encoding="utf-8")

# Force the module default AWAY from the store. This is what makes the bug catchable.
app.SETTINGS_FILE = work / "MODULE_DEFAULT.json"

print("-- the trap --")
check("module default is NOT the store (else the bug is invisible)",
      app.SETTINGS_FILE != store)

# ── window 1: save both kinds ─────────────────────────────────────────────
w1 = sw.Api(window=None, settings=json.loads(store.read_text(encoding="utf-8")),
            path=store)
r1 = w1.profile_save("DeepSeek fp8",
                     {"server_url": "https://openrouter.ai/api/v1",
                      "api_key": "sk-or-v1-x",
                      "model_name": "deepseek/deepseek-v4.1-flash-1017",
                      "provider_routing": "only=deepinfra/fp8, nofallback"},
                     "openrouter")
r2 = w1.profile_save("Desktop Strata",
                     {"server_url": "http://10.0.4.96:47832/v1",
                      "api_key": "k2", "model_name": "iq3_s"}, "server")
check("saving reports success", bool(r1.get("ok")) and bool(r2.get("ok")),
      (r1.get("message"), r2.get("message")))

print("\n-- the write landed in the right file --")
disk = json.loads(store.read_text(encoding="utf-8"))
saved = disk.get("connection_profiles") or []
check("both profiles are in the STORE", len(saved) == 2, len(saved))
check("the module-default file was never written",
      not app.SETTINGS_FILE.exists(), app.SETTINGS_FILE)
check("the store still has the connection settings",
      disk.get("server_url") == "http://a/v1", disk.get("server_url"))

# ── window 2: a fresh open, as the parent would do it ─────────────────────
print("\n-- close and reopen --")
w2 = sw.Api(window=None, settings=json.loads(store.read_text(encoding="utf-8")),
            path=store)
rows = w2.profiles_list()["profiles"]
names = [p["name"] for p in rows]
check("reopened window lists both profiles", len(names) == 2, names)
check("the OpenRouter profile survived", "DeepSeek fp8" in names, names)
check("the IP server profile survived", "Desktop Strata" in names, names)
kinds = {p["name"]: p["kind"] for p in rows}
check("the OpenRouter kind survived", kinds.get("DeepSeek fp8") == "openrouter", kinds)
check("the server kind survived", kinds.get("Desktop Strata") == "server", kinds)
check("has_key survived for both", all(p["has_key"] for p in rows), rows)
check("the api key itself is still withheld from the list",
      all("api_key" not in p for p in rows), rows[0] if rows else None)

# ── apply reads the key back from disk ────────────────────────────────────
vals = w2.profile_apply("Desktop Strata").get("values") or {}
check("apply returns the key from the reopened window", vals.get("api_key") == "k2",
      vals)
check("apply returns the model", vals.get("model_name") == "iq3_s", vals)

# ── delete persists too ───────────────────────────────────────────────────
print("\n-- delete --")
w2.profile_delete("DeepSeek fp8")
w3 = sw.Api(window=None, settings=json.loads(store.read_text(encoding="utf-8")),
            path=store)
names3 = [p["name"] for p in w3.profiles_list()["profiles"]]
check("a delete survives reopen", names3 == ["Desktop Strata"], names3)

# ── a profile saved then replaced keeps ONE entry, across a reopen ────────
w3.profile_save("Desktop Strata",
                {"server_url": "http://10.0.4.99:1/v1", "api_key": "k3"}, "server")
w4 = sw.Api(window=None, settings=json.loads(store.read_text(encoding="utf-8")),
            path=store)
rows4 = w4.profiles_list()["profiles"]
check("re-saving across sessions replaces, not duplicates", len(rows4) == 1, rows4)
check("the newer URL is the one on disk",
      rows4[0]["server_url"] == "http://10.0.4.99:1/v1", rows4[0])

shutil.rmtree(work, ignore_errors=True)
print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
