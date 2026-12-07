# -*- coding: utf-8 -*-
r"""Model residency + why a model list comes back empty.

WHY THE RESIDENCY HALF IS NOT JUST TESTING _entry_is_loaded. The measured bug
(2026-11-18, temporary server after the ai-server board died) is that the app
could not see its own loaded model. The live server at 10.0.4.96:47832 answers
/models with exactly one entry and NO residency field anywhere in it:

    {"id":"iq3_s","object":"model","owned_by":"strata",
     "meta":{"instanceId":"7e79...","gpus":[0],
             "label":"Qwen3.8-Flash-Next IQ3_S","aliases":["iq3_s"]}}

loaded_model_ids() returned [] for that. The consequence is not cosmetic: the
404 model_not_found self-heal only substitutes a name when it can see exactly
ONE loaded model, so on this server a stale Model Name stopped being repairable,
and the banner said "(none reported loaded)" while the app was holding a valid
id. So the suite drives the real entry through the real functions, and pins the
over-trust direction too: presence-is-residency is allowed ONLY for a dialect
that marks itself, never merely because a flag is missing. LM Studio and Ollama
list every installed model, and reading absence as "loaded" there would make the
app claim a model is resident when it is not - the failure that turns a clear
error into a silent one.

The errors-dict half pins the other measured symptom: fetch_model_info returned
[] for a wrong URL, a dead server, a rejected key and a server with no /models,
all identically. A user staring at an empty model list could not tell which.
"""
import io
import json
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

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


import deskpilot as app                                           # noqa: E402

# ── 1. the payload as measured, byte for byte ──────────────────────────────
LIVE = {"id": "iq3_s", "object": "model", "owned_by": "strata",
        "meta": {"instanceId": "7e79f1a2", "gpus": [0],
                 "label": "Qwen3.8-Flash-Next IQ3_S", "aliases": ["iq3_s"]}}

print("\n-- the measured live entry --")
check("live entry has no residency field anywhere",
      not any(k in LIVE for k in ("loaded", "status", "state", "max_model_len")))
check("_entry_is_loaded(live) is True", app._entry_is_loaded(LIVE) is True,
      app._entry_is_loaded(LIVE))
check("loaded_model_ids(live) names it",
      list(app.loaded_model_ids([LIVE])) == ["iq3_s"],
      list(app.loaded_model_ids([LIVE])))
check("the dialect marker is a positive one, not an absence test",
      "strata" in app.CTX_PRESENCE_IS_LOADED_OWNERS)

# ── 2. the over-trust direction, which is the dangerous one ────────────────
print("\n-- absence of a flag must NOT become 'loaded' --")
lmstudio = {"id": "llama-3.3-70b", "object": "model",
            "state": {"status": "not_loaded"}}
check("LM Studio explicit not_loaded stays False",
      app._entry_is_loaded(lmstudio) is False)
ollama = {"id": "qwen3.8:27b", "name": "qwen3.8:27b", "model": "qwen3.8:27b",
          "modified_at": "2026-11-01T00:00:00Z", "size": 17000000000,
          "details": {"family": "qwen3", "parameter_size": "27B"}}
check("Ollama catalogue entry (no flag, no marker) stays False",
      app._entry_is_loaded(ollama) is False, app._entry_is_loaded(ollama))
plain = {"id": "gpt-4o-mini", "object": "model", "created": 1, "owned_by": "openai"}
check("plain OpenAI entry stays False", app._entry_is_loaded(plain) is False)
check("a strata entry with no id is not invented",
      app._entry_is_loaded({"owned_by": "strata"}) is False)
check("a real negative beats the dialect default",
      app._entry_is_loaded({"id": "x", "owned_by": "strata", "loaded": False}) is False)
check("owned_by is matched case-insensitively",
      app._entry_is_loaded({"id": "x", "owned_by": "Strata"}) is True)
check("an unmarked dialect is still not trusted",
      app._entry_is_loaded({"id": "x", "owned_by": "somethingelse"}) is False)

# ── 3. the dialects that already worked must keep working ──────────────────
print("\n-- regressions on the dialects already handled --")
check("Unsloth loaded=True", app._entry_is_loaded(
    {"id": "m", "loaded": True, "context_length": 32768}) is True)
check("Unsloth loaded=False", app._entry_is_loaded(
    {"id": "m", "loaded": False}) is False)
check("Strata nested status.value", app._entry_is_loaded(
    {"id": "m", "status": {"value": "loaded"}}) is True)
check("Strata nested status not loaded", app._entry_is_loaded(
    {"id": "m", "status": {"value": "not_loaded"}}) is False)
check("Radiance/vLLM max_model_len dialect", app._entry_is_loaded(
    {"id": "qwen4exp", "max_model_len": 262144}) is True)
check("vLLM list of many models still resolves ids",
      list(app.loaded_model_ids([{"id": "a", "max_model_len": 8},
                                 {"id": "b", "max_model_len": 8}])) == ["a", "b"])

# ── 4. the self-heal the residency bug was blocking ───────────────────────
print("\n-- the 404 self-heal can now act on this server --")
# What the user tends to have saved after a server swap: a name from the OLD box.
stale = "qwen4exp"
canon, status = app.normalize_model_name(stale, [LIVE])
check("stale name does not resolve on the new server",
      status != "resolved", (canon, status))
loaded = list(app.loaded_model_ids([LIVE]))
new_id = canon if status == "resolved" else (loaded[0] if len(loaded) == 1 else "")
check("single-loaded fallback now supplies the right id", new_id == "iq3_s", new_id)

# ── 5. fetch_model_info must say WHY it failed ────────────────────────────
print("\n-- fetch_model_info failure reporting --")
e = {}
check("no url returns []", app.fetch_model_info("", "", errors=e) == [])
check("no url says so", "no server URL" in str(e.get("reason")), e)

e = {}
got = app.fetch_model_info("http://127.0.0.1:1/v1", "k", timeout=3, errors=e)
check("refused returns []", got == [])
check("refused names the cause", "nothing listening" in str(e.get("reason")), e)

e = {}
got = app.fetch_model_info("http://no-such-host.invalid:9/v1", "k", timeout=5,
                           errors=e)
check("bad hostname returns []", got == [])
check("bad hostname mentions resolving",
      "resolve" in str(e.get("reason")).lower(), e)

e = {}
check("old signature still works (no errors kwarg)",
      app.fetch_model_info("http://127.0.0.1:1/v1", "k", timeout=3) == [])


class _StatusHandler(BaseHTTPRequestHandler):
    code = 401
    body = b'{"error":{"message":"Invalid API key"}}'

    def do_GET(self):
        self.send_response(self.code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *a):
        pass


def _serve(code, body):
    _StatusHandler.code = code
    _StatusHandler.body = body
    srv = HTTPServer(("127.0.0.1", 0), _StatusHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


print("\n-- HTTP statuses are distinguished from connection failures --")
for code, needle in ((401, "key"), (404, "path"), (429, "rate")):
    srv, port = _serve(code, b'{"error":{"message":"server says no"}}')
    try:
        e = {}
        got = app.fetch_model_info("http://127.0.0.1:%d/v1" % port, "k",
                                   timeout=5, errors=e)
        check("HTTP %d returns []" % code, got == [])
        check("HTTP %d reports the status" % code,
              ("HTTP %d" % code) in str(e.get("reason")), e)
        check("HTTP %d adds the actionable hint" % code,
              needle in str(e.get("reason")).lower(), e)
        check("HTTP %d keeps the server's own words" % code,
              "server says no" in str(e.get("detail")), e)
    finally:
        srv.shutdown()
        srv.server_close()

srv, port = _serve(200, b"this is not json")
try:
    e = {}
    got = app.fetch_model_info("http://127.0.0.1:%d/v1" % port, "k", timeout=5,
                               errors=e)
    check("non-JSON 200 returns []", got == [])
    check("non-JSON 200 says it was not JSON",
          "json" in str(e.get("reason")).lower(), e)
finally:
    srv.shutdown()
    srv.server_close()

# ── 6. the chat banner: three shapes, and the dead end must be gone ───────
print("\n-- the model_not_found banner --")
w = app._model_not_found_words("The model 'x' was not found", ["iq3_s"], [LIVE])
check("loaded models are named", "iq3_s" in w, w)
check("tells the user where to fix it", "Model Name" in w, w)

# The OpenRouter case: 480 valid ids, none 'loaded'. The old text said
# "(none reported loaded)" and pointed at a list the user could not see.
proxy = [{"id": "qwen/qwen3.8-27b"}, {"id": "anthropic/claude-sonnet-4.5"}]
w2 = app._model_not_found_words("model not found", [], proxy)
check("proxy server no longer says 'none reported loaded'",
      "none reported loaded" not in w2, w2)
check("proxy server shows the ids it actually has",
      "qwen/qwen3.8-27b" in w2, w2)
check("proxy server states the count", "2 model(s)" in w2, w2)
check("proxy server explains routing", "does not host" in w2 or "routes" in w2, w2)

w3 = app._model_not_found_words("model not found", [], [])
check("unreadable list says that, not 'none loaded'",
      "Could not read the model list" in w3, w3)
check("unreadable list points at Test connection", "Test connection" in w3, w3)

big = [{"id": "m%d" % i} for i in range(30)]
w4 = app._model_not_found_words("nope", [], big)
check("a huge list is truncated, not dumped", w4.count("m0,") == 1 and "…" in w4,
      w4[-200:])
check("banner never raises on junk entries",
      isinstance(app._model_not_found_words("x", [], [{"nope": 1}, None]), str))

# ── 7. the model browser rows (OpenRouter: 480 entries, none loaded) ───────
# Measured against the live catalogue: 480 entries, 929,939 B, 0.26 s, and the
# list mixes in image / embedding / speech models that cannot answer a chat
# completion at all. Choosing one of those is a guaranteed failure, so they are
# dropped, and models that cannot do tool calls are flagged rather than hidden.
print("\n-- model_browser_rows --")
CAT = [
    {"id": "google/gemini-4-neon", "name": "Gemini 4 Neon",
     "context_length": 1048576,
     "architecture": {"output_modalities": ["text", "image"]},
     "supported_parameters": ["tools", "temperature"]},
    {"id": "google/gemini-4-neon:image", "name": "Gemini Image",
     "architecture": {"output_modalities": ["image"]},
     "supported_parameters": []},
    {"id": "openai/embeddings-002", "name": "Embeddings",
     "architecture": {"output_modalities": ["embedding"]}},
    {"id": "anthropic/claude-sonnet-4.5", "name": "Claude Sonnet 4.5",
     "context_length": 1000000,
     "architecture": {"output_modalities": ["text"]},
     "supported_parameters": ["tools"]},
    {"id": "some/plain-chat", "name": "Plain Chat",
     "context_length": 8192,
     "architecture": {"output_modalities": ["text"]},
     "supported_parameters": ["temperature"]},
    # Measured: 106 of 480 OpenRouter entries are catalog variants whose ONLY
    # endpoint is /api/v1/batches. They cannot serve a chat completion, and they
    # read like a spelling of the real model right next to it in the list.
    {"id": "google/gemini-4-neon:batch", "name": "Gemini 4 Neon (batch)",
     "context_length": 1048576,
     "architecture": {"output_modalities": ["text"]},
     "endpoints": ["/api/v1/batches"],
     "supported_parameters": ["tools"]},
    # A variant that DOES serve chat (e.g. :free / :nitro) must be kept - dropping
    # those would hide models the user can genuinely use.
    {"id": "inclusionai/ling-3.2-flash:free", "name": "Ling (free)",
     "context_length": 131072,
     "architecture": {"output_modalities": ["text"]},
     "endpoints": ["/api/v1/chat/completions", "/api/v1/messages"],
     "supported_parameters": ["tools"]},
]
rows = app.model_browser_rows(CAT)
ids = [r["id"] for r in rows]
check("non-text models are dropped",
      "google/gemini-4-neon:image" not in ids and "openai/embeddings-002" not in ids,
      ids)
check("batch-only variants are dropped",
      "google/gemini-4-neon:batch" not in ids, ids)
check("chat-serving variants are kept",
      "inclusionai/ling-3.2-flash:free" in ids, ids)
check("text-capable models are kept", len(ids) == 4, ids)
check("tool-capable sort first",
      ids[0] == "anthropic/claude-sonnet-4.5" and rows[0]["tools"] is True, ids)
# Tool-capable group is alphabetical, so a long list is scannable: anthropic/* before
# google/* before inclusionai/*. Context is shown per row, not used as the order.
check("within tool-capable, alphabetical by id",
      ids[:4] == ["anthropic/claude-sonnet-4.5", "google/gemini-4-neon",
                  "inclusionai/ling-3.2-flash:free", "some/plain-chat"], ids)
check("an entry with no endpoints field is kept (local servers send none)",
      "some/plain-chat" in ids, ids)
check("ctx is read from context_length", any(r["ctx"] == 1048576 for r in rows),
      [r["ctx"] for r in rows])
check("no-tools is flagged, not hidden",
      any(r["id"] == "some/plain-chat" and r["tools"] is False
          and r["tools_known"] is True for r in rows))
check("the no-tools model is sorted last", ids[-1] == "some/plain-chat", ids)
check("context is carried on the row even though it is not the sort key",
      any(r["id"] == "google/gemini-4-neon" and r["ctx"] == 1048576 for r in rows))

# A local server reports none of these fields. Absence must mean UNKNOWN, never
# 'unsupported' - hiding or flagging a perfectly good local model on the basis of
# a missing field is the same class of error as reading absence as 'loaded'.
local = [{"id": "iq3_s", "object": "model", "owned_by": "strata",
          "meta": {"instanceId": "7e79", "gpus": [0], "aliases": ["iq3_s"]}}]
lrows = app.model_browser_rows(local)
check("local server keeps its model", [r["id"] for r in lrows] == ["iq3_s"], lrows)
check("unknown tool support is not 'no tools'",
      lrows[0]["tools_known"] is False and lrows[0]["tools"] is False, lrows[0])
check("no bogus ctx invented for a local entry", lrows[0]["ctx"] == 0, lrows[0])

check("rows survive junk", all(isinstance(r["id"], str) for r in
                               app.model_browser_rows([None, 5, {"id": "ok"}])))
check("empty input gives empty rows", app.model_browser_rows([]) == [])
check("None input does not raise", app.model_browser_rows(None) == [])
many = [{"id": "m%d" % i, "supported_parameters": ["tools"]} for i in range(900)]
mrows = app.model_browser_rows(many)
check("the browser list is capped, not 900 rows",
      len(mrows) == app.MODEL_BROWSER_MAX, len(mrows))

# ── 8. what a user COPIES off a model's web page must resolve ─────────────
# Measured against the live OpenRouter catalogue: 7 of 10 realistic pastes used to
# fail SILENTLY - the value saved fine and then 404'd at chat time, which is the
# worst failure shape because nothing tells the user until a turn dies. The owner
# browses openrouter.ai and picks a model there, so this is the actual path in.
print("\n-- pasted model references --")
TARGET = "deepseek/deepseek-v4.1-flash-1017"
CAT2 = [
    {"id": TARGET, "name": "DeepSeek: DeepSeek V4.1 Flash 1017",
     "context_length": 163840},
    {"id": "deepseek/deepseek-v4.1-flash-20261017",
     "name": "DeepSeek: DeepSeek V4.1 Flash 20261017", "context_length": 163840},
    {"id": "qwen/qwen3.8-27b", "name": "Qwen: Qwen3.8 27B",
     "context_length": 262144},
]
PASTES = [
    (TARGET, "the exact id"),
    ("https://openrouter.ai/" + TARGET, "full URL"),
    ("openrouter.ai/" + TARGET, "URL without scheme"),
    ("https://openrouter.ai/models/" + TARGET, "URL with /models/"),
    ("https://openrouter.ai/" + TARGET + "/", "trailing slash"),
    ("https://openrouter.ai/" + TARGET + "?tab=providers", "query string"),
    ("https://openrouter.ai/" + TARGET + "#pricing", "fragment"),
    ("DeepSeek: DeepSeek V4.1 Flash 1017", "full display name"),
    ("DeepSeek V4.1 Flash 1017", "display name without provider prefix"),
    ("deepseek-v4.1-flash-1017", "id without namespace"),
    ("  " + TARGET + "  ", "surrounding whitespace"),
]
for text, label in PASTES:
    canon, status = app.normalize_model_name(text, CAT2)
    check("paste resolves: %s" % label, canon == TARGET, (text, canon, status))

# The resolver must not invent a match. A wrong id has to stay wrong so the server
# can reject it loudly, rather than being silently rewritten to a different model.
for text, label in (("deepseek/deepseek-v9-imaginary", "nonexistent id"),
                    ("totally unrelated text", "garbage"),
                    ("", "empty")):
    canon, status = app.normalize_model_name(text, CAT2)
    check("no false match: %s" % label, canon == text.strip() and status == "unknown",
          (text, canon, status))

# A bare id that is a SUFFIX of two entries is genuinely ambiguous - it must not
# pick one, because picking wrong silently bills the wrong model.
amb = [{"id": "a/dup", "name": "A"}, {"id": "b/dup", "name": "B"}]
canon, status = app.normalize_model_name("dup", amb)
check("ambiguous suffix is not guessed", status == "ambiguous", (canon, status))

# A local server's display_name spelling must keep working (Unsloth).
uns = [{"id": "qwen3.8-flash-next-iq3_s", "display_name": "Qwen3.8 Flash Next"}]
canon, status = app.normalize_model_name("Qwen3.8 Flash Next", uns)
check("Unsloth display_name still resolves",
      canon == "qwen3.8-flash-next-iq3_s", (canon, status))

# ── 9. pricing, in the unit people compare ────────────────────────────────
print("\n-- price formatting --")
check("per-token dollars become per-million",
      app._price_per_million("0.000003") == "$3.00", app._price_per_million("0.000003"))
check("a cheap model keeps 3 decimals",
      app._price_per_million("0.0000003") == "$0.300",
      app._price_per_million("0.0000003"))
check("an expensive model rounds to whole dollars",
      app._price_per_million("0.00015") == "$150", app._price_per_million("0.00015"))
# The one wrong answer that costs money: a missing price must NOT render as $0.00.
for bad in (None, "", "abc", 0, "0", -1):
    check("no fake $0.00 for %r" % (bad,), app._price_per_million(bad) == "",
          app._price_per_million(bad))

note = app.model_price_note({"pricing": {"prompt": "0.0000003",
                                          "completion": "0.0000012"}})
check("price note names both directions", "in" in note and "out" in note, note)
check("price note says per 1M tokens", "1M tokens" in note, note)
check("a local entry with no pricing gives no note",
      app.model_price_note({"id": "iq3_s"}) == "")
check("junk pricing gives no note",
      app.model_price_note({"pricing": "nope"}) == "")

# Time-of-day overrides: quoting only the peak price overstates the bill, quoting
# only the cheap one understates it. Both must appear.
ov = app.model_price_note({"pricing": {"prompt": "0.0000006",
                                        "completion": "0.0000024",
                                        "overrides": [
                                            {"prompt": "0.0000003",
                                             "completion": "0.0000012"}]}})
check("an off-peak override is reported", "off-peak" in ov, ov)
check("the override price is shown", "$0.300" in ov, ov)
check("the peak price is still shown", "$0.600" in ov, ov)

# ── 10. provider routing (OpenRouter's `provider` request object) ─────────
# A router maps one model id to many upstreams at different quantization and price
# (measured: 50 providers for one DeepSeek id). Blank must mean "let the router
# choose", which is a good default - so the parser returns None, not {}.
print("\n-- provider routing --")
for blank in ("", "   ", None):
    check("blank routing sends nothing (%r)" % (blank,),
          app.provider_routing_body({"provider_routing": blank}) is None)
check("missing key sends nothing", app.provider_routing_body({}) is None)
check("None settings sends nothing", app.provider_routing_body(None) is None)

# The documented form is 'order=deepseek,fireworks'. Splitting on commas turns the
# second provider into a bare token - measured: it was silently dropped, which sends
# a routing preference that is not what the user typed.
check("a comma list keeps every provider",
      app.provider_routing_body({"provider_routing": "order=deepseek,fireworks"})
      == {"order": ["deepseek", "fireworks"]},
      app.provider_routing_body({"provider_routing": "order=deepseek,fireworks"}))
check("quant list keeps every tier",
      app.provider_routing_body({"provider_routing": "quant=fp8,fp16"})
      == {"quantizations": ["fp8", "fp16"]})
check("only=", app.provider_routing_body({"provider_routing": "only=deepseek"})
      == {"only": ["deepseek"]})
check("ignore=", app.provider_routing_body({"provider_routing": "ignore=azure"})
      == {"ignore": ["azure"]})
check("sort=price", app.provider_routing_body({"provider_routing": "sort=price"})
      == {"sort": "price"})
check("nofallback maps to allow_fallbacks False",
      app.provider_routing_body({"provider_routing": "nofallback"})
      == {"allow_fallbacks": False})
check("zdr maps to zdr True",
      app.provider_routing_body({"provider_routing": "zdr"}) == {"zdr": True})
check("several directives combine",
      app.provider_routing_body(
          {"provider_routing": "order=deepseek, nofallback, quant=fp8"})
      == {"order": ["deepseek"], "allow_fallbacks": False,
          "quantizations": ["fp8"]})
check("quantization names are lowercased",
      app.provider_routing_body({"provider_routing": "quant=FP8"})
      == {"quantizations": ["fp8"]})
# The owner's own snippet pins provider.only=['deepinfra/fp8'] + allow_fallbacks
# False. A provider slug carries a quantization suffix and a slash - it must pass
# through untouched, and a space-separated flag must not be swallowed into the name
# (measured: it produced only=['deepinfra/fp8 nofallback'], a provider that does not
# exist, so the request fails naming nothing the user typed).
OWNER = {"only": ["deepinfra/fp8"], "allow_fallbacks": False}
for form in ("only=deepinfra/fp8, nofallback",
             "only=deepinfra/fp8,nofallback",
             "only=deepinfra/fp8 nofallback",
             "nofallback, only=deepinfra/fp8"):
    check("owner's pin parses: %r" % form,
          app.provider_routing_body({"provider_routing": form}) == OWNER,
          app.provider_routing_body({"provider_routing": form}))
check("a provider slug keeps its slash and quant suffix",
      app.provider_routing_body({"provider_routing": "only=deepinfra/fp8"})
      == {"only": ["deepinfra/fp8"]})
# A typo must not silently change which provider bills the user.
for junk in ("garbage", "sort=bogus", "order=", "=x", "sort=pricey"):
    check("junk is ignored, not guessed (%r)" % junk,
          app.provider_routing_body({"provider_routing": junk}) is None,
          app.provider_routing_body({"provider_routing": junk}))

# ── 11. connection profiles ───────────────────────────────────────────────
# Switching servers used to mean retyping a URL and key; on OpenRouter it meant
# re-pasting a snippet. These pin the store AND the secret handling, because a
# profile list is the one place in this window where a wrong behaviour leaks a key.
print("\n-- connection profiles --")
S0 = {}
check("no profiles by default", app._profiles(S0) == [])
check("a non-list value does not crash", app._profiles({"connection_profiles": "x"}) == [])
check("junk entries are skipped",
      app._profiles({"connection_profiles": [None, 5, {"name": ""},
                                               {"name": "ok"}]})[0]["name"] == "ok")

VALS = {"server_url": "http://10.0.4.96:47832/v1", "api_key": "sk-secret-1",
        "model_name": "iq3_s", "provider_routing": ""}
S1 = app.profile_upsert(S0, "Desktop Strata", VALS, "server")
check("a profile is stored", len(app._profiles(S1)) == 1)
check("the server kind is recorded", app._profiles(S1)[0]["kind"] == "server")
check("the key is stored with it", app._profiles(S1)[0]["api_key"] == "sk-secret-1")
check("upsert did not mutate the input", app._profiles(S0) == [])

# Saving the same name twice must REPLACE, not duplicate: two entries that disagree
# about which is current is exactly the bug a dropdown cannot show you.
# NOTE the two spellings are deliberate. 'Desktop Strata' then 'desktop strata'
# exercises the case-insensitive path; the control c218 breaks the filter entirely
# and is caught by the SAME-NAME case below, so both spellings must be pinned or
# the control passes for the wrong reason (measured: it did).
S2 = app.profile_upsert(S1, "desktop strata",
                        dict(VALS, server_url="http://new/v1"), "server")
check("re-saving the same name replaces it", len(app._profiles(S2)) == 1,
      len(app._profiles(S2)))
check("re-saving is case-insensitive",
      app._profiles(S2)[0]["server_url"] == "http://new/v1")
# Exact-same-name save must not duplicate either. Without this, removing the
# name filter appends a second entry and the dropdown shows the profile twice.
S2b = app.profile_upsert(S2, "desktop strata",
                         dict(VALS, server_url="http://third/v1"), "server")
check("re-saving the identical name does not duplicate",
      len(app._profiles(S2b)) == 1, [r["name"] for r in app._profiles(S2b)])
check("the latest value wins",
      app._profiles(S2b)[0]["server_url"] == "http://third/v1",
      app._profiles(S2b)[0])

OR = {"server_url": "https://openrouter.ai/api/v1", "api_key": "sk-or-v1-x",
      "model_name": "deepseek/deepseek-v4.1-flash-1017",
      "provider_routing": "only=deepinfra/fp8, nofallback"}
S3 = app.profile_upsert(S2, "DeepSeek fp8", OR, "openrouter")
check("two profiles coexist", len(app._profiles(S3)) == 2)
check("the OpenRouter kind is recorded",
      [r for r in app._profiles(S3) if r["name"] == "DeepSeek fp8"][0]["kind"]
      == "openrouter")

# Applying must return the key (the form needs it) and nothing it does not set.
applied = app.profile_apply(S3, "DeepSeek fp8")
check("apply returns the key", applied.get("api_key") == "sk-or-v1-x")
check("apply returns the model",
      applied.get("model_name") == "deepseek/deepseek-v4.1-flash-1017")
check("apply returns the provider pin",
      applied.get("provider_routing") == "only=deepinfra/fp8, nofallback")
check("apply does not invent keys", "temperature" not in applied)
check("apply on an unknown name is empty", app.profile_apply(S3, "nope") == {})
check("apply is case-insensitive",
      app.profile_apply(S3, "deepseek FP8").get("model_name")
      == "deepseek/deepseek-v4.1-flash-1017")

S4 = app.profile_delete(S3, "DeepSeek fp8")
check("delete removes only that profile", len(app._profiles(S4)) == 1)
check("delete of an unknown name is a no-op",
      len(app._profiles(app.profile_delete(S4, "nope"))) == 1)

# A profile with no key must not claim to have one - the UI greys "Load" on that.
S5 = app.profile_upsert(S4, "No key", {"server_url": "http://x/v1"}, "server")
nk = [r for r in app._profiles(S5) if r["name"] == "No key"][0]
check("a profile with no key stores an empty one", nk["api_key"] == "")

# The cap exists so a runaway loop cannot make the settings file unbounded.
big = {}
for i in range(app.CONNECTION_PROFILES_MAX + 12):
    big = app.profile_upsert(big, "p%d" % i, {"server_url": "http://x/v1"})
check("profiles are capped",
      len(app._profiles(big)) == app.CONNECTION_PROFILES_MAX,
      len(app._profiles(big)))

# ── 12. pasting an OpenRouter sample ─────────────────────────────────────
# The model page hands you a code sample, not a form. Copying four values out of it
# by hand is where typos come from, so the paste has to be understood directly.
print("\n-- pasting a sample --")
SAMPLE = '''from openai import OpenAI

client = OpenAI(
  base_url="https://openrouter.ai/api/v1",
  api_key="sk-or-v1-abc123",
)

response = client.chat.completions.create(
  model="deepseek/deepseek-v4.1-flash-1017",
  messages=[{"role": "user", "content": "hi"}],
  extra_body={
          "provider": {
            "only": [
              "deepinfra/fp8"
            ],
            "allow_fallbacks": False
          },
          "reasoning": {"enabled": True}
        }
)'''
got = app.parse_connection_snippet(SAMPLE)
check("sample: base_url", got.get("server_url") == "https://openrouter.ai/api/v1", got)
check("sample: api_key", got.get("api_key") == "sk-or-v1-abc123", got)
check("sample: model",
      got.get("model_name") == "deepseek/deepseek-v4.1-flash-1017", got)
check("sample: provider pin",
      got.get("provider_routing") == "only=deepinfra/fp8, nofallback", got)
# The extracted pin must feed the real parser and produce the documented object.
check("sample pin round-trips into a request body",
      app.provider_routing_body(got) == {"only": ["deepinfra/fp8"],
                                        "allow_fallbacks": False},
      app.provider_routing_body(got))

# JSON paste, same result.
J = ('{"base_url":"https://openrouter.ai/api/v1","api_key":"k2",'
     '"model":"m/x","provider":{"only":["a/fp8"],"allow_fallbacks":false}}')
gj = app.parse_connection_snippet(J)
check("json: all four fields",
      gj.get("server_url") == "https://openrouter.ai/api/v1" and gj.get("api_key") == "k2"
      and gj.get("model_name") == "m/x"
      and gj.get("provider_routing") == "only=a/fp8, nofallback", gj)

# Partial pastes must fill only what they found - never blank a field the user set.
check("a bare url fills only the url",
      app.parse_connection_snippet('base_url="http://x/v1"')
      == {"server_url": "http://x/v1"})
check("nothing recognisable gives nothing",
      app.parse_connection_snippet("hello world") == {})
check("empty paste gives nothing", app.parse_connection_snippet("") == {})
check("None paste gives nothing", app.parse_connection_snippet(None) == {})
check("junk never raises",
      isinstance(app.parse_connection_snippet("{{{{[[[\"" ), dict))

# ── 13. thinking text: the field name differs per server ──────────────────
# The owner reported 'I can't see the thinking text when connected to open router'.
# Measured: the stream loop and the non-streaming path both read ONLY
# reasoning_content, while OpenRouter sends `reasoning`. The reasoning was arriving
# on the wire and being dropped silently - no error, nothing to notice. Both paths
# now share _reasoning_text_of, so they cannot drift apart again.
print("\n-- reasoning field spellings --")


class _Msg:
    def __init__(self, **kw):
        self.model_extra = kw.pop("extra", None) or {}
        for k, v in kw.items():
            setattr(self, k, v)


check("DeepSeek/vLLM reasoning_content",
      app._reasoning_text_of(_Msg(reasoning_content="a")) == "a")
check("OpenRouter reasoning",
      app._reasoning_text_of(_Msg(reasoning="b")) == "b")
check("OpenRouter reasoning inside model_extra",
      app._reasoning_text_of(_Msg(extra={"reasoning": "c"})) == "c")
check("thinking (Anthropic-style gateways)",
      app._reasoning_text_of(_Msg(extra={"thinking": "d"})) == "d")
check("reasoning_details list is joined",
      app._reasoning_text_of(_Msg(extra={"reasoning_details":
                                         [{"text": "x"}, {"text": "y"}]})) == "xy")
check("reasoning_details 'content' key also read",
      app._reasoning_text_of(_Msg(extra={"reasoning_details":
                                         [{"content": "z"}]})) == "z")
check("no reasoning gives empty string", app._reasoning_text_of(_Msg()) == "")
check("None gives empty string", app._reasoning_text_of(None) == "")
# A server that sends two spellings must not have its thinking duplicated - the
# transcript would show the same paragraph twice.
check("two spellings are not double-counted",
      app._reasoning_text_of(_Msg(reasoning_content="once", reasoning="dup"))
      == "once")
check("_reply_reasoning uses the same rule",
      app._reply_reasoning(_Msg(reasoning="via helper")) == "via helper")
check("_reply_reasoning still handles reasoning_content",
      app._reply_reasoning(_Msg(reasoning_content="native")) == "native")

# ── 14. thinking + temperature reach a ROUTER in the shape it expects ─────
# Measured with a local stub server that captured the real request body: on an
# OpenRouter URL the app sent ONLY chat_template_kwargs, `reasoning` was null, and
# the owner's "High" never arrived. Temperature was always correct (top level).
print("\n-- thinking dialect by endpoint --")
OR = "https://openrouter.ai/api/v1"
LOCAL = "http://10.0.4.96:47832/v1"

check("openrouter is detected as a router", app.is_router_url(OR) is True)
check("a local server is not a router", app.is_router_url(LOCAL) is False)
check("blank url is not a router", app.is_router_url("") is False)

check("router: High -> reasoning.effort high",
      app.chat_thinking_extra_body({"thinking": "High"}, OR)
      == {"reasoning": {"effort": "high"}},
      app.chat_thinking_extra_body({"thinking": "High"}, OR))
check("router: Medium -> medium",
      app.chat_thinking_extra_body({"thinking": "Medium"}, OR)
      == {"reasoning": {"effort": "medium"}})
check("router: Low -> low",
      app.chat_thinking_extra_body({"thinking": "Low"}, OR)
      == {"reasoning": {"effort": "low"}})
# XHigh means 'as much as the model allows', which OpenRouter calls max.
check("router: XHigh -> max",
      app.chat_thinking_extra_body({"thinking": "XHigh"}, OR)
      == {"reasoning": {"effort": "max"}},
      app.chat_thinking_extra_body({"thinking": "XHigh"}, OR))
check("router: Off -> enabled false",
      app.chat_thinking_extra_body({"thinking": "Off"}, OR)
      == {"reasoning": {"enabled": False}})
check("router: Default sends nothing",
      app.chat_thinking_extra_body({"thinking": "Default"}, OR) is None)
check("router: junk sends nothing",
      app.chat_thinking_extra_body({"thinking": "banana"}, OR) is None)

# The local dialect must be untouched by the router branch.
check("local: High still uses chat_template_kwargs",
      app.chat_thinking_extra_body({"thinking": "High"}, LOCAL)
      == {"chat_template_kwargs": {"reasoning_effort": "high"}})
check("local: XHigh still uses xhigh",
      app.chat_thinking_extra_body({"thinking": "XHigh"}, LOCAL)
      == {"chat_template_kwargs": {"reasoning_effort": "xhigh"}})
check("local: Off still uses enable_thinking",
      app.chat_thinking_extra_body({"thinking": "Off"}, LOCAL)
      == {"enable_thinking": False})
# No URL passed (older callers) must behave exactly as before the split.
check("no url defaults to the local dialect (back-compatible)",
      app.chat_thinking_extra_body({"thinking": "High"})
      == {"chat_template_kwargs": {"reasoning_effort": "high"}})
# A router must never be handed the template extension, and vice versa: sending the
# wrong one means the setting is refused or ignored while the UI looks fine.
check("router output never contains chat_template_kwargs",
      all("chat_template_kwargs" not in (app.chat_thinking_extra_body(
          {"thinking": t}, OR) or {}) for t in ("Off", "Low", "Medium", "High", "XHigh")))
check("local output never contains a reasoning object",
      all("reasoning" not in (app.chat_thinking_extra_body(
          {"thinking": t}, LOCAL) or {}) for t in ("Off", "Low", "Medium", "High", "XHigh")))
check("every DeskPilot level maps to a valid OpenRouter effort",
      set(app.OPENROUTER_EFFORT.values()) <= {"max", "xhigh", "high", "medium",
                                             "low", "minimal", "none"},
      app.OPENROUTER_EFFORT)

# The retry ladder: which server errors mean 'drop the thinking block and retry'.
# This is a named predicate because the loop it lives in cannot be unit-tested, and
# that is exactly how the router spelling went missing - a refusal naming `reasoning`
# was treated as a hard failure, killing the turn instead of retrying without it.
print("\n-- thinking-refusal ladder --")
for msg in ("Unrecognized request argument: enable_thinking",
            "chat_template_kwargs is not supported",
            "Unexpected reasoning effort high.",
            "invalid reasoning_effort value",
            "provider does not support reasoning",
            "reasoning is not allowed for this model"):
    check("refusal recognised: %r" % msg[:34], app.is_thinking_refusal(msg) is True,
          msg)
check("refusal recognised case-insensitively",
      app.is_thinking_refusal("REASONING not supported") is True)
for msg in ("model_not_found", "context length exceeded", "rate limited",
            "insufficient credits", "", None):
    check("not a thinking refusal: %r" % (msg,),
          app.is_thinking_refusal(msg) is False, msg)
check("the router spelling is in the hint list",
      "reasoning" in app.THINKING_REFUSAL_HINTS)

# ── 15. a 401/403 must name the API key, and must not over-fire ────────────
# The owner hit "Model request failed: Error code: 401 - Missing Authentication
# header" with a blank key. The app had actually SENT a header - the local-server
# placeholder 'sk-local' - so the server's wording sent him hunting a header bug.
print("\n-- auth failure detection --")
for msg in ("Error code: 401 - Missing Authentication header",
            "Error code: 403 - Forbidden",
            "Invalid API key provided",
            "invalid_api_key",
            "No auth credentials found",
            "Missing Authentication header"):
    check("auth error recognised: %r" % msg[:34], app.is_auth_error(msg) is True, msg)
# The dangerous direction: bare '401'/'403' as substrings fired on token counts, so
# every context-overflow error would have been reported as an API-key problem.
for msg in ("Error code: 400 - context length exceeded: 140318 tokens",
            "maximum context length is 403123 tokens",
            "the request exceeded 401 tokens",
            "tool call failed with exit 403",
            "Error code: 429 - slow down",
            "model_not_found", "", None):
    check("not an auth error: %r" % (str(msg)[:34],),
          app.is_auth_error(msg) is False, msg)

# The banner must name the real cause. Blank key -> say the key is missing.
w = app._auth_failure_words("Error code: 401 - Missing Authentication header",
                            {"api_key": "", "server_url": "https://openrouter.ai/api/v1"})
check("blank-key banner says no key is set", "No API key is set" in w, w)
check("blank-key banner names the host", "openrouter.ai" in w, w)
check("blank-key banner explains the placeholder", "sk-local" in w, w)
check("blank-key banner says where to fix it", "API Key" in w, w)

w2 = app._auth_failure_words("Error code: 401 - invalid api key",
                             {"api_key": "sk-or-v1-x",
                              "server_url": "https://openrouter.ai/api/v1"})
check("key-set banner says it was rejected", "rejected" in w2, w2)
check("key-set banner does not claim the key is missing",
      "No API key is set" not in w2, w2)

# ── 16. token-soup diagnostics ────────────────────────────────────────────
# The owner got a wall of mixed-script garbage from a router on a second PC. The app
# cannot cause that, but it can (a) make the cause invisible and (b) carry sampler
# values from a local server that make it more likely. Both are pinned here.
print("\n-- token soup diagnostics --")

# A. the provider that answered must be shown: one model id, many upstreams at
# different quantizations, and a bad upstream is the usual cause.
UI = (HERE / "web_ui.html").read_text(encoding="utf-8")
check("the top bar renders which provider served the turn",
      "S.served_by" in UI)
check("served_by is in the chrome payload",
      '"served_by"' in (HERE / "web_main.py").read_text(encoding="utf-8"))

# B. sampler values that are legal but risky on a router must be flagged, and the
# check must stay silent on sane values (an always-on warning is noise).
check("top_k=20 on a router is flagged",
      any("Top K = 20" in n for n in app.restrictive_router_samplers(
          {"sampling_defaults": {"top_k": "20"}})))
check("top_k=0 is not flagged",
      app.restrictive_router_samplers({"sampling_defaults": {"top_k": "0"}}) == [])
check("blank settings are not flagged",
      app.restrictive_router_samplers({"sampling_defaults": {}}) == [])
check("no sampling_defaults key is not flagged",
      app.restrictive_router_samplers({}) == [])
check("junk is not flagged and does not raise",
      app.restrictive_router_samplers(
          {"sampling_defaults": {"top_k": "abc", "min_p": None}}) == [])
check("repetition_penalty above 1.0 is flagged",
      any("Repetition Penalty" in n for n in app.restrictive_router_samplers(
          {"sampling_defaults": {"repetition_penalty": "1.2"}})))
check("repetition_penalty=1.0 is not flagged",
      app.restrictive_router_samplers(
          {"sampling_defaults": {"repetition_penalty": "1.0"}}) == [])
check("min_p above 0 is flagged",
      any("Min P" in n for n in app.restrictive_router_samplers(
          {"sampling_defaults": {"min_p": "0.05"}})))
# The advice must name the fix, not just the symptom.
note = app.restrictive_router_samplers({"sampling_defaults": {"top_k": "20"}})[0]
check("the top_k note says how to turn it off", "0 (off)" in note, note)

# ── 17. Claude / Anthropic dialect, AND that it changes nothing else ──────
# Anthropic's OpenAI-compat layer breaks a turn outright on two counts:
#   max_tokens is REQUIRED on every request, and DeskPilot omits it when 0;
#   thinking is a {type,budget_tokens} object, not reasoning/chat_template_kwargs.
# The second half of this section is the important half: the owner's condition was
# "don't break connection to other providers", so every non-Claude shape is pinned
# against its pre-change value.
print("\n-- Anthropic dialect --")
ANTH = "https://api.anthropic.com/v1/"
LOCAL = "http://10.0.4.96:47832/v1"
OR = "https://openrouter.ai/api/v1"

print("\n-- the guard parses the HOST, so a lookalike cannot hijack it --")
for label, url, want in (("anthropic", ANTH, True),
                          ("subdomain", "https://foo.anthropic.com/v1", True),
                          ("local", LOCAL, False),
                          ("openrouter", OR, False),
                          ("lookalike in path",
                           "https://evil.example.com/api.anthropic.com/v1", False),
                          ("lookalike in query",
                           "https://evil.example.com/v1?u=api.anthropic.com", False),
                          ("prefix lookalike",
                           "https://api.anthropic.com.evil.example/v1", False),
                          ("empty", "", False)):
    check("is_anthropic_url: %s" % label, app.is_anthropic_url(url) is want, url)

print("\n-- Claude thinking is a body object with a legal budget --")
# budget_tokens must be >= 1024 and STRICTLY LESS than max_tokens, which the app
# now floors at 8192 for Claude. Measured: an earlier ladder used 8192+ and would
# have been rejected by that rule - failing the very turns thinking was for.
for lvl, want in (("Low", 2048), ("Medium", 3072), ("High", 4096),
                  ("XHigh", 4096)):
    got = app.chat_thinking_extra_body({"thinking": lvl}, ANTH)
    check("Claude %s -> budget %d" % (lvl, want),
          got == {"thinking": {"type": "enabled", "budget_tokens": want}}, got)
    check("Claude %s budget is >= 1024" % lvl, want >= 1024, want)
    check("Claude %s budget is < the 8192 floor" % lvl, want < 8192, want)
for lvl in ("Off", "Default", "junk", ""):
    check("Claude %r sends no thinking block" % lvl,
          app.chat_thinking_extra_body({"thinking": lvl}, ANTH) is None)
check("Claude never receives chat_template_kwargs",
      all("chat_template_kwargs" not in (app.chat_thinking_extra_body(
          {"thinking": t}, ANTH) or {}) for t in ("Off", "Low", "High", "XHigh")))
check("Claude never receives an OpenRouter reasoning object",
      all("reasoning" not in (app.chat_thinking_extra_body(
          {"thinking": t}, ANTH) or {}) for t in ("Off", "Low", "High")))

print("\n-- ⚠ OTHER PROVIDERS MUST BE UNCHANGED --")
# These are the pre-change values, written out literally. If adding Claude ever
# alters a local or router request, one of these fails - which is the owner's
# explicit condition.
for lvl, want in (("Off", {"enable_thinking": False}),
                  ("Low", {"chat_template_kwargs": {"reasoning_effort": "low"}}),
                  ("Medium", {"chat_template_kwargs": {"reasoning_effort": "medium"}}),
                  ("High", {"chat_template_kwargs": {"reasoning_effort": "high"}}),
                  ("XHigh", {"chat_template_kwargs": {"reasoning_effort": "xhigh"}}),
                  ("Default", None), ("junk", None)):
    check("local server %s unchanged" % lvl,
          app.chat_thinking_extra_body({"thinking": lvl}, LOCAL) == want,
          app.chat_thinking_extra_body({"thinking": lvl}, LOCAL))
for lvl, want in (("Off", {"reasoning": {"enabled": False}}),
                  ("Low", {"reasoning": {"effort": "low"}}),
                  ("Medium", {"reasoning": {"effort": "medium"}}),
                  ("High", {"reasoning": {"effort": "high"}}),
                  ("XHigh", {"reasoning": {"effort": "max"}}),
                  ("Default", None), ("junk", None)):
    check("OpenRouter %s unchanged" % lvl,
          app.chat_thinking_extra_body({"thinking": lvl}, OR) == want,
          app.chat_thinking_extra_body({"thinking": lvl}, OR))
# No URL at all must still mean the local dialect (older callers rely on it).
check("no url still means the local dialect",
      app.chat_thinking_extra_body({"thinking": "High"})
      == {"chat_template_kwargs": {"reasoning_effort": "high"}})

print("\n-- max_tokens: required by Claude, optional everywhere else --")
# This is the branch that decides whether a Claude turn works at all, and the one
# the owner's "don't break other providers" condition applies to. It is a named
# predicate so a control can break it and a test can see it (inline in the worker
# loop, the control stayed green).
check("Claude with max_tokens=0 still sends a value",
      app.chat_max_tokens({"server_url": ANTH, "max_tokens": 0}) == 8192,
      app.chat_max_tokens({"server_url": ANTH, "max_tokens": 0}))
check("Claude floors a small cap up to 8192",
      app.chat_max_tokens({"server_url": ANTH, "max_tokens": 512}) == 8192,
      app.chat_max_tokens({"server_url": ANTH, "max_tokens": 512}))
check("Claude keeps a larger cap as-is",
      app.chat_max_tokens({"server_url": ANTH, "max_tokens": 32000}) == 32000)
check("Claude's floor exceeds the highest thinking budget",
      app.chat_max_tokens({"server_url": ANTH, "max_tokens": 0}) > 4096)
# The other-provider direction: 0 must STILL mean "omit the key".
check("local server with max_tokens=0 omits the key",
      app.chat_max_tokens({"server_url": LOCAL, "max_tokens": 0}) is None)
check("OpenRouter with max_tokens=0 omits the key",
      app.chat_max_tokens({"server_url": OR, "max_tokens": 0}) is None)
check("local server keeps an explicit cap",
      app.chat_max_tokens({"server_url": LOCAL, "max_tokens": 4096}) == 4096)
check("OpenRouter keeps an explicit cap",
      app.chat_max_tokens({"server_url": OR, "max_tokens": 4096}) == 4096)
check("the uncapped retry still omits it for a local server",
      app.chat_max_tokens({"server_url": LOCAL, "max_tokens": 4096},
                          uncapped=True) is None)
check("junk max_tokens does not raise",
      app.chat_max_tokens({"server_url": LOCAL, "max_tokens": "abc"}) is None)
check("missing settings does not raise", app.chat_max_tokens({}) is None)

# ── 18. a tool that does not exist must not reach the permission prompt ────
# Reported: a dialog appeared asking to allow `write_file_test`, with Allow already
# highlighted. That name is not a tool - it came from a malformed call. Two harms:
# wasted attention on a dialog that cannot do anything, and "Always allow" would
# PERSIST a permission for a phantom, which no chip can ever show or clear. The
# dispatch already refused unknown names, but only AFTER the dialog.
print("\n-- phantom tools are refused before prompting --")


class _ToolProbe:
    _tool_exists = app.DeskpilotApp._tool_exists


_p = _ToolProbe()
_real = sorted(app.TOOL_SCHEMAS)
check("every registered tool is recognised (%d)" % len(_real),
      all(_p._tool_exists(n) for n in _real),
      [n for n in _real if not _p._tool_exists(n)])
check("the phantom from the report is refused",
      _p._tool_exists("write_file_test") is False)
check("a near-miss of a real tool is refused",
      _p._tool_exists("write_local_file2") is False)
check("an empty tool name is refused", _p._tool_exists("") is False)
check("None tool name is refused", _p._tool_exists(None) is False)
# MCP stays permissive: the server list can change between turns, and refusing a real
# MCP tool would be worse than asking about one that has gone away.
check("an mcp_ tool is allowed through",
      _p._tool_exists("mcp_playwright_click") is True)

# The guard must be exercised through the REAL dispatch, not _tool_exists() alone -
# a control that removes the guard from _execute_tool stayed GREEN while the suite
# only tested the helper, which proves nothing about what the app actually does.
print("\n-- the guard runs inside the real dispatch --")


def _minimal_app(perm_denies=True):
    """Bare DeskpilotApp with only what _execute_tool needs before any tool runs."""
    inst = object.__new__(app.DeskpilotApp)
    inst.settings = {"tool_permissions": {}}
    inst.chats = {"chats": {}, "order": []}
    inst._mcp_tools = {}
    seen = {"modal": 0}

    def _modal(*a, **k):
        seen["modal"] += 1
        return not perm_denies

    inst._ask_permission_modal = _modal
    return inst, seen


_inst, _seen = _minimal_app()
_out = app.DeskpilotApp._execute_tool(_inst, "write_file_test", {"path": "x"})
check("a phantom tool returns an Unknown-tool error",
      "Unknown tool" in str(_out), _out)
check("a phantom tool never opens the permission dialog",
      _seen["modal"] == 0, _seen)

# The opposite direction, so the guard cannot be "fixed" by refusing everything.
_inst2, _seen2 = _minimal_app(perm_denies=True)
_out2 = app.DeskpilotApp._execute_tool(_inst2, "write_local_file",
                                       {"path": "x", "content": "y"})
check("a real tool DOES reach the permission dialog", _seen2["modal"] == 1, _seen2)
check("a denied real tool does not run", "denied" in str(_out2).lower()
      or "permission" in str(_out2).lower(), _out2)

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)