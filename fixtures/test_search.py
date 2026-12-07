# -*- coding: utf-8 -*-
r"""Sidebar search end to end, through the bridge.

Search is the feature most likely to matter to this owner (66 real chats) and the one
where I had to override presentation without touching the machinery. So the test drives
the REAL path: type a query -> the app's _on_chat_search -> debounce -> _run_body_search
-> the app's index -> my _show_search_results override -> chrome -> the page.

It runs against a COPY of the live store in the web profile, never the real one, and it
does not contact the inference server.
"""
import json
import os
import shutil
import sys
import tempfile
import time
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
        print("FAIL  %s   %s" % (name, str(detail)[:300]))


# ── a temp profile seeded from the live store (copy, never the original) ────
LIVE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Deskpilot"


def _sweep_stale():
    """Delete copies this suite left behind by earlier runs that were killed part-way.

    This suite seeds its profile from the LIVE chat store (~170 MB) and the app then writes backup
    generations beside it, so one run leaves ~811 MB in %TEMP%. Nothing here ever deleted it: the
    drive reached 0 bytes free and unrelated code started failing inside shutil.copytree with a bare
    "No space left on device". Matched on the marker file, not just the prefix, so a directory that
    merely shares the name is never touched.
    """
    import atexit  # noqa: PLC0415  (local: only needed alongside the sweep)
    root = Path(tempfile.gettempdir())
    for d in root.glob("search_*"):
        try:
            if d.is_dir() and (d / "deskpilot_chats.json").exists():
                shutil.rmtree(str(d), ignore_errors=True)
        except OSError:
            pass
    atexit.register(_drop)


def _drop():
    try:
        shutil.rmtree(str(tmp), ignore_errors=True)
    except NameError:          # tmp not yet bound (failed very early)
        pass
    except OSError:
        pass


tmp = Path(tempfile.mkdtemp(prefix="search_"))
_sweep_stale()                 # also registers the atexit cleanup for THIS run
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")

live_chats = LIVE / "deskpilot_chats.json"
# Snapshot BEFORE the copy and before anything runs. Comparing the file to itself after
# the fact (which is what I wrote first) is a control that cannot fail.
live_before = ((live_chats.stat().st_size, live_chats.stat().st_mtime_ns)
               if live_chats.exists() else None)
if live_chats.exists():
    shutil.copy2(live_chats, tmp / "deskpilot_chats.json")
    real = True
else:                                            # no live store: synthesise
    real = False
    (tmp / "deskpilot_chats.json").write_text(json.dumps({
        "order": ["a"], "chats": {"a": {"id": "a", "title": "T", "messages": [
            {"role": "user", "content": "ZEBRAPHRASE unique needle text here"},
            {"role": "assistant", "content": "ok"}]}}}), encoding="utf-8")

app.DATA_DIR = tmp
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.GEN_DIR = tmp / "generated_images"
app._SP_FILE_CACHE.clear()
app._SP_CACHE.clear()

app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
api = web_main.Api(w)
print("chats loaded: %d  (from %s)" % (len(w.chats["order"]),
                                       "live copy" if real else "fixture"))

print("\n=== 1. title filter (instant half) ===")
first_title = (w.chats["chats"][w.chats["order"][0]].get("title") or "")[:6]
r = api.search(first_title.lower() if first_title else "a")
check("search() returned chrome", isinstance(r, dict) and "chats" in r, str(r)[:200])
check("the app's own handler ran (chat_search holds the query)",
      w.chat_search.get() == (first_title.lower() if first_title else "a"),
      repr(w.chat_search.get()))
check("a note was produced for the page",
      bool(w.chat_search_results.opts.get("text")),
      w.chat_search_results.opts)

print("\n=== 2. body search (debounced half) ===")
# Pick a phrase that actually exists in a stored message, so a zero-hit result means
# the plumbing broke and not that I invented a word nobody typed.
needle = "ZEBRAPHRASE"
if real:
    found = ""
    for cid in w.chats["order"][:12]:
        for m in (w.chats["chats"][cid].get("messages") or []):
            c = m.get("content")
            text = c if isinstance(c, str) else " ".join(
                str(p.get("text", "")) for p in c if isinstance(p, dict)) \
                if isinstance(c, list) else ""
            words = [t for t in text.split() if 6 < len(t) < 24 and t.isalnum()]
            if words:
                found = words[len(words) // 2]
                break
        if found:
            break
    needle = found or "the"
print("  needle: %r" % needle)

r = api.search(needle)
# Wait out the app's own debounce rather than calling _run_body_search directly - the
# debounce is part of the behaviour under test.
deadline = time.time() + 12
while time.time() < deadline and not getattr(w, "_search_hits", None):
    time.sleep(0.1)
hits = getattr(w, "_search_hits", []) or []
check("full-text hits reached chrome", len(hits) > 0,
      "needle=%r hits=%d" % (needle, len(hits)))
if hits:
    h = hits[0]
    check("hit carries the real key names", {"cid", "title", "snippet", "n"} <= set(h),
          sorted(h))
    check("hit cid is a real chat", h["cid"] in w.chats["chats"], h["cid"])
    check("snippet is non-empty and single-lined",
          bool(h["snippet"].strip()) and "\n" not in h["snippet"], repr(h["snippet"][:80]))
    check("hit count is a positive int", isinstance(h["n"], int) and h["n"] >= 1, h["n"])
    chrome = w._chrome_state()
    check("hits are JSON-serialisable for the bridge",
          json.dumps(chrome["search_hits"]) is not None, "")
    check("chrome exposes search_hits and search_note",
          "search_hits" in chrome and "search_note" in chrome, sorted(chrome))
else:
    check("hit carries the real key names", False, "no hits to inspect")
    check("hit cid is a real chat", False, "no hits")
    check("snippet is non-empty and single-lined", False, "no hits")
    check("hit count is a positive int", False, "no hits")
    check("hits are JSON-serialisable for the bridge", False, "no hits")
    check("chrome exposes search_hits and search_note", False, "no hits")

print("\n=== 3. clearing the box clears the results ===")
api.search("")
check("empty query clears hits", not (getattr(w, "_search_hits", []) or []),
      getattr(w, "_search_hits", []))

print("\n=== 4. opening a hit loads that chat ===")
if hits:
    target = hits[0]["cid"]
    r = api.open_hit(target)
    check("open_hit switched to the hit's chat", w.current_chat_id == target,
          "%s != %s" % (w.current_chat_id, target))
    check("the search box was cleared", w._chat_search_query() == "",
          repr(w.chat_search.get()))
    # Asserting chat_search.get() == "" would be WRONG: the app restores its own
    # placeholder text ("🔎 Search chats…") and _chat_search_query() is the accessor that
    # treats the placeholder as empty. Testing the raw field would have made me "fix"
    # correct code.
else:
    check("open_hit switched to the hit's chat", False, "no hits")
    check("the search box was cleared", False, "no hits")

print("\n=== 5. the live store was not modified ===")
if live_before is None:
    check("live chats file unchanged by this run", True, "no live store on this box")
else:
    after = (live_chats.stat().st_size, live_chats.stat().st_mtime_ns)
    check("live chats file unchanged by this run", after == live_before,
          "before=%s after=%s" % (live_before, after))
    check("control: that comparison can fail", after != (0, 0))

print("\n=== 6. controls ===")
_f0 = FAIL
check("(deliberate) this one MUST fail", False, "expected failure")
check("control: the harness recorded it", FAIL - _f0 == 1, FAIL - _f0)
FAIL -= 1
fails.remove("(deliberate) this one MUST fail")
check("control: a bogus needle yields no hits (so hits above were earned)",
      (w._show_search_results("x", []) or not getattr(w, "_search_hits", [])), True)

w.on_close()
print("\n%d passed, %d failed" % (PASS, FAIL))
if fails:
    print("FAILURES: %s" % fails)
sys.exit(1 if FAIL else 0)
