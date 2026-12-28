"""One request to a model, and everything that can go wrong with it.

The chat, agents, reviewers and the tester all ask through `call`. It streams, notices Stop at once and has the
only rules there are for dropped connections, empty and cut-off replies, unusable tool requests and refused
settings. Each rule works once for a request. Only a refused setting (once for each) and a cut-off reply (three
times) may take more. The caller builds the request, runs the tools and decides what a failure means to it."""
import itertools
import json
import queue
import re
import socket
import threading
import time
from types import SimpleNamespace as NS
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit
import uuid

import chatgpt_plan as plan
import loops
import desktop_runtime as runtime

RETRY_WAIT_S = 2.0           # before asking again after a dropped connection or a temporary server error
BUSY_WAIT_S = 30             # a busy server may ask for up to this long instead
CONTINUES = 3                # how often a reply that was cut off by length is continued
POLL_S = .05                 # how soon Stop is noticed
CONNECT_S = 15               # for reaching the server at all
PLAN_IDLE_SECONDS = 180      # ChatGPT without progress. Its keepalives do not count

NO_TEXT = "(A tool request was started here.)"
NO_WORDS = "(This reply was stopped.)"
NOT_RUN = ("[Your tool request could not be used: %s. Nothing was run. If you still need the tool, send the request "
           "again, complete and as a real tool call. Keep it short: write a long file in several steps.]")
DANGLING_INTENT_NUDGE = (
    "[Your message ended by announcing an action, but you did not emit the tool "
    "call for it. Do not restate the announcement or explain what you were about "
    "to do - emit the tool call now.]")
CIRCLES = ("[Your reply went round in circles: the same words came again and again, so it was stopped. What you found out before "
           "that still holds. Decide now what the next step is and do only that: one tool call, or your answer.]")
EMPTY = "the model sent an empty reply, twice"


def own_note(text) -> bool:
    """Is this one of the notes that `call` writes in the user's place? They stay in the conversation, but nobody typed them."""
    return str(text or "").strip().startswith((NOT_RUN.partition("%s")[0], DANGLING_INTENT_NUDGE, CIRCLES))


class Unreadable(TimeoutError):
    """The server goes on, but nothing of it can be read: no text, no thinking, no more of a tool request."""


class Reply:
    """What came back. `end` is "answer", "tools" (run `calls`), "full" (too long for the model's window), "stopped"
    or "failed", and `why` is the reason in words. `added` are the messages that the model has seen since the request:
    they belong in the history in front of this reply, or the next request does not start with the same words.
    An answer with a `why` was cut off. `heard` is what arrived for each request, also what was thrown away. Its calls
    are never run. `thoughts` is what the model thought, as the server sent it: {its field: text or blocks}."""

    def __init__(self):
        self.end = self.why = self.text = self.thinking = self.finish = self.model = self.provider = ""
        self.calls, self.added, self.heard, self.sent, self.thoughts, self.tries = [], [], [], {}, {}, 0
        self.error = self.usage = self.prefill = self.started = self.first = self.last = None

    def message(self):
        """This reply for the history of a task, with what the model thought. A model that writes nothing between its tool
        requests has nothing else that says why it asked for them, and DeepSeek wants its thinking back whenever tools are used."""
        out = dict(role="assistant", content=self.text, **self.thoughts)
        if self.calls:
            out["tool_calls"] = [dict(id=c["id"], type="function", function=dict(name=c["name"], arguments=c["arguments"])) for c in self.calls]
        return out


def said_before(reply):
    """What the model wrote in this call before it was asked again. `Reply.text` holds only its last words."""
    return [m["content"] for m in reply.added if m["role"] == "assistant" and m["content"] not in (NO_TEXT, NO_WORDS)]


class Watch:
    """What a caller wants to know while it waits. Everything here runs on the caller's own thread."""

    def opened(self, request):
        """This request is sent now."""

    def alive(self, doing, chars):
        """A sign of life: "waiting", "thinking", "writing" or "tool <name>", and how much has arrived."""

    def reading(self, end):
        """`end(size)` gives the end of what the model is writing now, whenever somebody wants to see it."""

    def served(self, model, provider):
        """Who answers."""

    def piece(self, kind, text):
        """More of the "text" or of the "thinking"."""

    def again(self, kind, words, keep):
        """The model is asked again. `words` says why. Of the text shown so far, only `keep` counts."""

    def spent(self, request, usage, model):
        """A request that got a reply is over. `usage` is what the server counted, or None."""


# ── Reading errors ───────────────────────────────────────────────────────────

# How servers name a thinking setting that they refuse. "reasoning" alone also occurs in other errors.
THINKING_REFUSAL_HINTS = ("enable_thinking", "chat_template_kwargs", "reasoning_effort", "reasoning effort", "reasoning")
FIELD_REJECTION_CUES = ("not support", "unsupported", "not allowed", "not permitted", "unrecognized", "unrecognised", "unknown",
                        "unexpected", "invalid", "extra input", "extra field", "extra_forbidden", "additional propert", "cannot be")
THINKING_FIELDS = frozenset(("chat_template_kwargs", "enable_thinking", "reasoning_effort", "reasoning", "thinking"))
_NEEDED = frozenset(("model", "messages", "stream", "tools", "tool_choice", "extra_body"))


def is_thinking_refusal(error_text: str) -> bool:
    """Is a server error about the thinking setting that was sent?"""
    low = str(error_text or "").lower()
    if any(h in low for h in THINKING_REFUSAL_HINTS if h != "reasoning"):
        return True
    return "reasoning" in low and any(c in low for c in FIELD_REJECTION_CUES)


def is_provider_field_refusal(error_text: str, server_url: str) -> bool:
    """Does this server not know the `provider` setting? Never true for a router: it knows the setting, its ordinary
    errors contain the word, and without the setting a prompt could reach a provider that the user has excluded."""
    if is_router_url(server_url):
        return False
    low = str(error_text or "").lower()
    return "provider" in low and any(c in low for c in FIELD_REJECTION_CUES)


def is_router_url(server_url: str) -> bool:
    """Does this address pass requests on to many providers (OpenRouter)? It takes a `reasoning` object instead of
    a chat template's settings, and it knows every model's thinking levels itself."""
    return "openrouter.ai" in str(server_url or "").strip().lower()


def is_anthropic_url(server_url: str) -> bool:
    """Is this Anthropic's own API? It needs max_tokens in every request. Only the host counts: somebody else's
    address can contain the same words."""
    try:
        host = urlsplit(str(server_url or "").strip().lower()).hostname or ""
    except ValueError:
        host = ""
    return host == "api.anthropic.com" or host.endswith(".anthropic.com")


_REVIEW_WINDOW_ERROR = r"exceeds?\s+(?:the\s+)?([\d,]{3,9})[- ]tokens?\s+context window"
_FULL = ("context_length_exceeded", "maximum context length", "max_context_length_exceeded", "context window is too large",
         "prompt is too long", "input is too long", "reduce the length of the messages", "too many tokens",
         "exceeds the maximum context", "insufficient space", "context overflow", "exceeds the context window",
         "leaves no room to answer", "exceeds the available context", "available context size")


def is_context_overflow_error(msg: str) -> bool:
    """Does the server say that the conversation no longer fits its window? A wrong key or model is not that."""
    low = str(msg or "").lower()
    return bool(re.search(_REVIEW_WINDOW_ERROR, low)) or any(k in low for k in _FULL)


# The status code is the best sign. The words are for servers and routers that put the error into the reply, and
# for a local engine that died and says so.
_TRANSIENT_HTTP_STATUS = (500, 502, 503, 504)
_TRANSIENT_STREAM_KEYWORDS = (
    "connection", "reset", "timed out", "timeout", "broken pipe",
    "remote end closed", "eof occurred", "incomplete read", "temporarily",
    "stopped unexpectedly", "engine stopped", "restarts it", "server_error",
    "server error", "internal server error", "bad gateway", "service unavailable",
    "gateway timeout", "upstream error", "provider returned error", "overloaded",
    "server disconnected",
)


def _is_transient_stream_error(e: BaseException) -> bool:
    """Can the same request work if it is sent again?"""
    if isinstance(e, (plan.StreamInterrupted, plan.PlanUnavailable)) or (type(e) is plan.PlanError and str(e) == plan.EARLY_END):
        return True
    # Limits, denied access and an expired session all send the user to Settings.
    if isinstance(e, plan.PlanError) and "Settings >" in str(e):
        return False
    if isinstance(e, (ConnectionError, TimeoutError)):
        return True
    code = getattr(e, "status_code", None) or getattr(e, "status", None)
    try:
        if code is not None and int(code) in _TRANSIENT_HTTP_STATUS:
            return True
    except (TypeError, ValueError):
        pass
    m = str(e).lower()
    return any(k in m for k in _TRANSIENT_STREAM_KEYWORDS)


def retry_in(error):
    """How many seconds to wait before asking again, or None when that cannot help."""
    status = getattr(error, "status_code", None)
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    asked = None
    for name, unit in (("retry-after-ms", .001), ("retry-after", 1)):
        try:
            asked = float(headers.get(name)) * unit
            break
        except (TypeError, ValueError):
            pass
    if asked is not None and not asked <= BUSY_WAIT_S or status == 429 and asked is None:
        return None
    if status == 429 or status in (408, 409) or isinstance(status, int) and status >= 500 or _is_transient_stream_error(error):
        return max(asked or 0, RETRY_WAIT_S)
    return None


def _why(error, quiet, key):
    """The reason for a failure, in the server's own words where it gave some. Some servers repeat the `key` in it."""
    kinds = " ".join(type(e).__name__ for e in (error, error.__cause__) if e is not None)
    if isinstance(error, Unreadable):
        return "the server went on for %d minutes, but nothing readable came" % max(1, quiet // 60)
    if "ConnectTimeout" in kinds:
        return "the server could not be reached"
    if "Timeout" in kinds:
        return "the model sent nothing for %s" % ("%d minutes" % (quiet // 60) if quiet >= 120 else "%d second%s" % (quiet, "s" * (quiet != 1)))
    words = " ".join(str(error).split()) or type(error).__name__
    cause = " ".join(str(error.__cause__ or "").split())
    if cause and cause not in words and type(error).__name__ == "APIConnectionError":
        words += " (%s)" % cause
    return (words.replace(key, "<hidden>") if len(key) > 7 else words)[:1000]


# ── Thinking levels ──────────────────────────────────────────────────────────
# A local model's chat template decides which levels it takes. The server lists them when it refuses one. That list
# is kept for each server and model. "none" and "minimal" turn thinking off, so they are not levels here.
REASONING_TIER_ORDER = ("low", "medium", "high", "xhigh")
THINK_LABEL = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "XHigh"}
_THINKING_TIERS: Dict[str, Tuple[str, ...]] = {}
_THINKING_TIERS_LOCK = threading.Lock()


def _thinking_tier_key(server_url: str, model: str) -> str:
    return (server_url or "").strip().rstrip("/").lower() + "|" + (model or "").strip().lower()


def parse_reasoning_tiers(msg: str) -> Tuple[str, ...]:
    """The levels that a refusal says it takes, lowest first, or () when it names none. The JSON list wins over prose,
    and of prose only the clause after "supported types" or "it takes" counts: the refused level is named as well."""
    if not msg:
        return ()
    found = set()
    m = re.search(r'"supported"\s*:\s*\[([^\]]*)\]', msg)
    if m:
        found = {w for w in re.findall(r"[a-z]+", m.group(1).lower()) if w in REASONING_TIER_ORDER}
    if not found:
        clause = ""
        for pat in (r'supported (?:types|levels?|efforts?|values?)\b(.*)', r"\bit takes\b(.*)"):
            m = re.search(pat, msg, re.I)
            if m:
                clause = re.split(r"[.;]", m.group(1), maxsplit=1)[0]
                break
        found = {w for w in re.findall(r"[a-z]+", clause.lower()) if w in REASONING_TIER_ORDER}
    return tuple(t for t in REASONING_TIER_ORDER if t in found)


def remember_reasoning_tiers(server_url: str, model: str, tiers) -> None:
    if tiers:
        with _THINKING_TIERS_LOCK:
            _THINKING_TIERS[_thinking_tier_key(server_url, model)] = tuple(tiers)


def known_reasoning_tiers(server_url: str, model: str) -> Tuple[str, ...]:
    with _THINKING_TIERS_LOCK:
        return _THINKING_TIERS.get(_thinking_tier_key(server_url, model), ())


def clamp_reasoning_effort(effort: str, tiers) -> str:
    """The nearest level that the server takes, the higher one of two: "high" becomes "xhigh" where there is no
    "high". "" means: send it as the user chose it. It never means: no thinking."""
    legal = tuple(t for t in tiers or () if t in REASONING_TIER_ORDER)
    if not legal or effort in legal or effort not in REASONING_TIER_ORDER:
        return ""
    i = REASONING_TIER_ORDER.index(effort)
    return min(legal, key=lambda t: (abs(REASONING_TIER_ORDER.index(t) - i), -REASONING_TIER_ORDER.index(t)))


def level_words(asked: str, to: str) -> str:
    return "This model has no '%s' thinking level. Using '%s' instead." % (THINK_LABEL.get(asked, asked), THINK_LABEL.get(to, to))


def clamp_thinking_body(body: Optional[dict], server_url: str, model: str) -> Tuple[Optional[dict], str, str]:
    """(what to send, the level asked for, the level sent instead). The last two are "" when nothing changes."""
    eff = ((body or {}).get("chat_template_kwargs") or {}).get("reasoning_effort")
    to = clamp_reasoning_effort(str(eff), known_reasoning_tiers(server_url, model)) if eff else ""
    if not to:
        return body, "", ""
    return {"chat_template_kwargs": {"reasoning_effort": to}}, str(eff), to


# ── Reading a reply ──────────────────────────────────────────────────────────

def _reasoning_text_of(obj: Any) -> str:
    """The thinking in a message or a piece of one. Servers call it reasoning_content (vLLM, llama.cpp, DeepSeek),
    reasoning (OpenRouter) or thinking. OpenRouter's reasoning_details count only when there is no plain text."""
    if obj is None:
        return ""
    extra = getattr(obj, "model_extra", None) or {}
    val = next((v for v in (getattr(obj, k, None) or extra.get(k) for k in ("reasoning_content", "reasoning", "thinking")) if v), None)
    if not val:
        rd = extra.get("reasoning_details") or getattr(obj, "reasoning_details", None)
        bits = [b.get("text") or b.get("content") for b in rd if isinstance(b, dict)] if isinstance(rd, list) else []
        val = "".join(b for b in bits if isinstance(b, str))
    if isinstance(val, list):
        return "".join(str(x) for x in val if isinstance(x, str))
    return val if isinstance(val, str) else (str(val) if val else "")


THOUGHTS = ("reasoning_details", "reasoning_content", "reasoning", "thinking")      # if a server fills several, the first has it all


class Thoughts:
    """What a model thought in one chat, for its next requests. Only in memory: it is never saved. `who` is the server and
    the model, and nobody else gets it. The server's own template decides what of it the model sees."""

    def __init__(self):
        self.who, self.kept = None, {}

    def __len__(self):
        return len(self.kept)

    @staticmethod
    def _name(m):
        return m.get("ts"), m.get("content") or "", tuple(c.get("id") for c in m.get("tool_calls") or ())

    def keep(self, who, message, thoughts):
        if who != self.who:
            self.who, self.kept = who, {}
        if thoughts:
            self.kept[self._name(message)] = thoughts

    def give(self, who, messages):
        """The messages of the whole chat, each with its thinking. What is no longer in the chat is forgotten."""
        if who != self.who or not self.kept:
            return messages
        out, left = [], {}
        for m in messages:
            name = self._name(m) if isinstance(m, dict) and m.get("role") == "assistant" and not isinstance(m.get("content"), list) else None
            if name in self.kept:
                left[name] = self.kept[name]
                m = dict(m, **left[name])
            out.append(m)
        self.kept = left
        return out


def _keep_thoughts(kept, piece):
    """Add a piece of the model's thinking to what has arrived, in the server's own field, so that it can go back as it was."""
    extra = getattr(piece, "model_extra", None) or {}
    for field in THOUGHTS:
        new = getattr(piece, field, None) or extra.get(field)
        if new and isinstance(new, str):
            kept[field] = kept.get(field, "") + new
        elif new and isinstance(new, list) and field == "reasoning_details":
            blocks = kept.setdefault(field, [])
            for block in (dict(b) if isinstance(b, dict) else dict(vars(b)) for b in new if isinstance(b, (dict, NS))):
                # As OpenRouter's own library does it: text goes on until its signature, a summary goes on, and encrypted
                # blocks stay as they are. The number in a block does not say what belongs together.
                last, words = blocks[-1] if blocks else {}, {"reasoning.text": "text", "reasoning.summary": "summary"}.get(str(block.get("type")))
                if (not words or last.get("type") != block["type"] or last.get("signature")
                        or not all(isinstance(b.get(words) or "", str) for b in (last, block))):
                    blocks.append(block)
                    continue
                last[words] = (last.get(words) or "") + (block.get(words) or "")
                last.update({k: block[k] for k in ("signature", "format") if block.get(k) and not last.get(k)})


def _whole(value):
    """A character that came in two halves is one again, as an emoji can. Nobody takes half of one back."""
    if isinstance(value, str):
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {k: _whole(v) for k, v in value.items()}
    return [_whole(v) for v in value] if isinstance(value, list) else value


def without_thinking(messages):
    """The messages without what the model thought: for a server that refuses it, or for another model."""
    return [{k: v for k, v in m.items() if k not in THOUGHTS} if any(k in m for k in THOUGHTS) else m for m in messages]


def _usage_dict(u: Any) -> Optional[dict]:
    """What a reply used, as a plain dict: the client library hands back an object."""
    if u is None or isinstance(u, dict):
        return u
    out = {}
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        try:
            v = getattr(u, k, None)
            if v is not None:
                out[k] = int(v)
        except Exception:
            pass
    for field, key in (("prompt_tokens_details", "cached_tokens"), ("prompt_tokens_details", "cache_write_tokens"),
                       ("completion_tokens_details", "reasoning_tokens")):
        info = getattr(u, field, None)
        n = info.get(key) if isinstance(info, dict) else getattr(info, key, None)
        if isinstance(n, int):
            out.setdefault(field, {})[key] = n
    try:
        c = getattr(u, "cost", None)             # OpenRouter says what the reply cost
        c = (getattr(u, "model_extra", None) or {}).get("cost") if c is None else c
        if c is not None:
            out["cost"] = float(c)
    except Exception:
        pass
    return out or None


def _announces_pending_action(text: str) -> bool:
    """Does the reply end with a promise, "Let me check the tests:", and nothing after it? A long text that ends with
    a colon is something else."""
    t = (text or "").rstrip("`*'\"\u201d\u2019)]} \t\r\n")
    return t.endswith(":") and len(t) <= 1200


_THOUGHTS = re.compile(r"\A\s*<(think|analysis|reasoning)>.*?(?:</\1>|\Z)", re.I | re.S)
_MARKUP = re.compile(r"<(?:tool_calls?|function_call|arg_key)(?=[:\s>])|<\|tool_call(?:s)?_begin\|>", re.I)
_CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)


def without_thoughts(text):
    """The text without thinking that a model has put in front of it."""
    return _THOUGHTS.sub("", text).strip()


_CUT = ("length", "max_tokens", "max_output_tokens")


class _Part:
    """What one request brought."""
    circling = False                            # its text or its thinking goes round in circles

    def __init__(self):
        self.text = self.thinking = self.finish = self.model = self.provider = self.loop = self.doing = ""
        self.slots, self.drafts, self.thoughts, self.chars = {}, {}, {}, 0
        self.pieces, self.silent, self.read, self.unknown, self.circles = 0, 0.0, None, set(), loops.Circles()
        self.usage = self.prefill = self.first = self.last = None

    def overdue(self, quiet):
        """Has it brought nothing readable for more than `quiet` seconds since its first sign? Before that, the server may still
        be reading the request."""
        if self.read is None:
            return False
        now = time.monotonic() - self.read
        self.silent = max(self.silent, now)
        return bool(quiet) and now > quiet

    def end(self, size=3000):
        """The end of what it is writing now: its thinking, its text, or the file or command in its tool request."""
        if not self.doing.startswith("tool"):
            return (self.thinking if self.doing == "thinking" else self.text)[-size:]
        now = list((self.drafts or self.slots).values())[-1:]
        raw = (now[0] if self.drafts else now[0]["arguments"])[-2*size:] if now else ""
        # It is JSON that is not finished. Only its escapes are in the way of reading it.
        raw = re.sub(r"\\(?:u[0-9a-fA-F]{0,3})?$", "", raw)
        text = re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda m: chr(int(m[1][1:], 16)) if len(m[1]) == 5
                      else {"n": "\n", "t": "\t", "r": "", "b": "", "f": ""}.get(m[1], m[1]), raw, flags=re.S)
        return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")[-size:]

    def calls(self):
        slots = self.slots or {i: dict(id="", name=self.loop, arguments=text) for i, text in self.drafts.items()}
        return [dict(id=s["id"] or "call_" + uuid.uuid4().hex[:10], name=s["name"], arguments=s["arguments"] or "{}")
                for s in slots.values()]

    def unusable(self, offered):
        """What is wrong with its tool request, or ""."""
        if self.loop:
            return "it kept repeating itself"
        if not self.slots:
            if self.finish in ("tool_calls", "function_call"):
                return "it was announced but did not arrive"
            return "it was written as plain text" if offered and _MARKUP.search(_CODE.sub("", self.text)) else ""
        if self.finish in _CUT:
            return "it was cut off by the length limit"
        for call in self.calls():
            try:
                if not isinstance(json.loads(call["arguments"]), dict) or not call["name"]:
                    return "it has no tool name or no readable arguments"
            except (ValueError, RecursionError):
                return "its JSON is incomplete or malformed"
        return ""


class Line:
    """A client whose requests have a connection of their own, so that Stop can hang up at any moment, also while the server
    has sent nothing yet. A server with one slot would go on for nobody and keep the next request waiting. `client` is
    shared by the whole app, so its connections cannot be closed. One that is not from the `openai` library is used as it
    is: ChatGPT's opens a connection for each request already."""

    def __init__(self, client):
        self.client, self._http, self._connection, self._over, self._lock = client, None, None, False, threading.Lock()
        if type(client).__module__.partition(".")[0] == "openai":     # ChatGPT works without that library
            import openai
            self._http = openai.DefaultHttpxClient(event_hooks={"request": [self._watch]})
            self.client = client.with_options(http_client=self._http)

    def _watch(self, request):
        request.extensions["trace"] = self._event

    def _event(self, name, info):
        """Reported for every step of a request. What a step returns can be the new connection, or the same one encrypted."""
        found = info.get("return_value")
        if hasattr(found, "get_extra_info"):
            with self._lock:
                self._connection, over = found, self._over
            if over:
                self.hang_up()                   # Stop came while it was connecting

    def hang_up(self):
        with self._lock:
            self._over, connection = True, self._connection
        if connection is not None:
            try:                                 # tells the server, also on Linux while another thread reads from it
                socket.socket.shutdown(connection.get_extra_info("socket"), socket.SHUT_RDWR)
            except (OSError, TypeError):
                pass                             # it has ended by itself
            try:
                connection.close()               # wakes that thread on Windows
            except OSError:
                pass
        self.close()

    def close(self):
        try:
            if self._http is not None:
                self._http.close()
        except Exception:
            pass


class _Stream:
    """Reads a reply on a thread of its own, so that the caller can stop waiting for it at any moment."""

    def __init__(self, client, request, stop, overdue=lambda: False):
        """`overdue()`: has it been too long since anything readable came? Asked while nothing comes. A server that only says
        that it is still there keeps the connection from timing out."""
        self.stop, self.stopped, self.overdue = stop, False, overdue
        self._items, self._over = queue.Queue(maxsize=64), threading.Event()
        self._line, self._response, self._lock = Line(client), None, threading.Lock()
        threading.Thread(target=self._read, args=(self._line.client, request), name="DeskPilot-response", daemon=True).start()

    def _put(self, kind, value=None):
        while not self._over.is_set():
            try:
                self._items.put((kind, value), timeout=POLL_S)
                return True
            except queue.Full:
                pass
        return False

    def _read(self, client, request):
        try:
            if self._over.is_set():
                return
            response = client.chat.completions.create(**request)
            on_plan = isinstance(response, plan._Stream)
            if on_plan:
                response.last_progress = time.monotonic()
            with self._lock:
                self._response = response
            for chunk in [response] if getattr(response, "choices", None) is not None else self._chunks(response, on_plan):
                if not self._put("chunk", chunk):
                    return
                # ChatGPT's last piece is complete and has the usage. Do not wait for the connection to close.
                if on_plan and chunk.choices and chunk.choices[0].finish_reason:
                    break
        except BaseException as exc:
            self._put("error", exc)
        finally:
            self._put("end")
            self._close()

    @staticmethod
    def _chunks(response, on_plan):
        raw = None if on_plan else getattr(response, "response", None)
        if "json" not in str(getattr(raw, "headers", {}).get("content-type", "")):
            return response
        # The server ignored `stream` and sent its whole reply, or it does stream and only the label is wrong.
        body, start, blank = raw.iter_bytes(), b"", b"\xef\xbb\xbf \t\r\n"          # a byte order mark is blank too
        while not start.lstrip(blank) and (piece := next(body, None)) is not None:
            start += piece
        if start.lstrip(blank)[:1] not in (b"{", b"["):
            raw.iter_bytes = lambda *a, **k: itertools.chain([start], body)
            return response
        whole = json.loads(start + b"".join(body), object_hook=lambda d: NS(**d))
        if getattr(whole, "choices", None) is None:
            error = getattr(whole, "error", None)
            raise RuntimeError(str(getattr(error, "message", None) or error or "the server sent no reply"))
        return [whole]

    def _close(self):
        with self._lock:
            response, self._response = self._response, None
        try:
            if response is not None:
                response.close()
        except Exception:
            pass

    def __iter__(self):
        while not self.stop():
            try:
                kind, value = self._items.get(timeout=POLL_S)
            except queue.Empty:
                if isinstance(self._response, plan._Stream):
                    last = getattr(self._response, "last_progress", None)
                    if last is not None and time.monotonic() - last >= PLAN_IDLE_SECONDS:
                        raise plan.StreamInterrupted("ChatGPT sent nothing for %g minutes. Nothing was run." % (PLAN_IDLE_SECONDS / 60))
                elif self.overdue():
                    raise Unreadable("nothing readable")
                continue
            if self.stop():
                break                           # what comes with or after Stop does not count
            if kind == "error":
                raise value
            if kind == "end":
                return
            yield value
        self.stopped = True

    def close(self):
        """Ends the reply, also at the server."""
        self._over.set()
        self._line.hang_up()
        if self._response is not None:
            threading.Thread(target=self._close, name="DeskPilot-close-response", daemon=True).start()


_KNOWN = {"role", "content", "tool_calls", "refusal", "function_call", "audio", "annotations", "token_ids", *THOUGHTS}


def _receive(stream, part, watch, quiet=0):
    """Reads the reply into `part`. After its first sign it must not go on for more than `quiet` seconds with nothing that can
    be read. Before that, the server may still be reading the request."""
    doing = "waiting"

    def mark(kind, chars):
        nonlocal doing
        doing = part.doing = kind
        part.chars += chars
        if chars or part.read is None:
            part.read = time.monotonic()
        part.last = time.time()
        part.first = part.first or part.last
    for chunk in stream:
        part.pieces += 1
        part.overdue(0)                              # how long this one took
        timing = getattr(chunk, "timings", None)
        timing = timing if isinstance(timing, dict) else getattr(timing, "__dict__", {})
        part.prefill = timing.get("prompt_per_second") or part.prefill
        u = getattr(chunk, "usage", None)
        if u is not None:
            part.usage = u.model_dump() if hasattr(u, "model_dump") else _usage_dict(u)
        model = part.model or str(getattr(chunk, "model", None) or "")
        provider = part.provider or str((getattr(chunk, "model_extra", None) or {}).get("provider") or "")
        if (model, provider) != (part.model, part.provider):
            part.model, part.provider = model, provider
            watch.served(model, provider)
        sign = getattr(chunk, "sign", None)          # ChatGPT sends a tool request once it is complete. Until then: signs of it
        if sign is not None:
            mark("tool " + sign.name if sign.name else "thinking", len(sign.text))
            if sign.name:
                part.drafts[sign.index] = part.drafts.get(sign.index, "") + sign.text
                if part.circles.more("tool", sign.text, sign.index):
                    part.loop = sign.name
        choice = next(iter(getattr(chunk, "choices", None) or ()), None)
        part.finish = str(getattr(choice, "finish_reason", None) or part.finish).lower()
        delta = getattr(choice, "delta", None) or getattr(choice, "message", None)
        thinking, text = _reasoning_text_of(delta), getattr(delta, "content", None) or ""
        _keep_thoughts(part.thoughts, delta)
        part.unknown |= {k for k, v in (getattr(delta, "model_extra", None) or {}).items() if v and k not in _KNOWN}
        if thinking and part.circles.more("thinking", thinking) or text and part.circles.more("text", text):
            part.circling = True
        if thinking:
            part.thinking += thinking
            mark("thinking", len(thinking))
            watch.piece("thinking", thinking)
        if text:
            part.text += text
            mark("writing", len(text))
            watch.piece("text", text)
        for i, tc in enumerate(getattr(delta, "tool_calls", None) or ()):
            index, fn = getattr(tc, "index", None), getattr(tc, "function", None)
            slot = part.slots.setdefault(i if index is None else index, dict(id="", name="", arguments=""))
            slot["id"] = str(getattr(tc, "id", None) or slot["id"])
            name, added = str(getattr(fn, "name", None) or ""), str(getattr(fn, "arguments", None) or "")
            slot["name"] += name if name != slot["name"] else ""
            slot["arguments"] += added
            mark("tool " + slot["name"], 0 if part.drafts else len(added))
            if part.circles.more("tool", added, index):
                part.loop = slot["name"]
        watch.alive(doing, part.chars)
        if part.loop or part.circling:
            break
        if part.overdue(quiet):
            raise Unreadable("nothing readable")


# ── Asking ───────────────────────────────────────────────────────────────────

class _Safely:
    """A display that breaks must not cost the reply."""

    def __init__(self, watch):
        self._watch = watch

    def __getattr__(self, name):
        method = getattr(self._watch, name)

        def run(*args, **more):
            try:
                method(*args, **more)
            except Exception as exc:
                runtime.event("model.watch_failed", exc)
        setattr(self, name, run)
        return run


def _limited(client, quiet):
    """The client with this limit on silence, and without retries of its own."""
    if not hasattr(client, "with_options"):
        return client
    limit = quiet
    if not isinstance(client, plan.Client):         # loading the library takes a while, and ChatGPT does not need it
        try:
            from openai import Timeout
            limit = Timeout(quiet, connect=min(quiet, CONNECT_S))
        except ImportError:
            pass
    return client.with_options(timeout=limit, max_retries=0)


def _without(request, names, url):
    """The request without these settings, and with a thinking level that the server is known to take."""
    gone = set(names) | (THINKING_FIELDS if "thinking" in names else set())
    out = {k: v for k, v in request.items() if k not in gone}
    body = {k: v for k, v in (out.pop("extra_body", None) or {}).items() if k not in gone}
    kwargs = body.get("chat_template_kwargs")
    to = "" if is_router_url(url) else clamp_thinking_body(body, url, request.get("model"))[2]
    if to:
        body["chat_template_kwargs"] = dict(kwargs, reasoning_effort=to)
    return dict(out, extra_body=body) if body else out


def _refused(error, sent, url, fixed):
    """The settings that the server named as the reason for its refusal."""
    if isinstance(error, plan.PlanError):
        return {"_browser_activation"} & set(sent) if isinstance(error, plan.PlanRequestRejected) else set()
    if getattr(error, "status_code", None) in (401, 402, 403, 429):
        return set()
    low, body = str(error).lower(), sent.get("extra_body") or {}
    names = {*sent, *body} - _NEEDED - set(fixed)
    if "stream_options" in names and "include_usage" in low:
        return {"stream_options"}
    if names & THINKING_FIELDS and is_thinking_refusal(low):
        return {"thinking"}
    if "extra_body" in low:
        return names & set(body)
    if not is_provider_field_refusal(low, url):
        names -= {"provider"}
    return {k for k in names - THINKING_FIELDS if re.search(r"(?<!\w)%s(?!\w)" % re.escape(k), low)}


def turned_down(error):
    """Did the server itself refuse this request, for something else than the account, its limits or a full window? Some say so
    in a reply that began well."""
    status = getattr(error, "status_code", None)
    refused = status not in (401, 402, 403, 429) if isinstance(status, int) else type(error).__name__ in ("APIError", "RuntimeError")
    return refused and not is_context_overflow_error(str(error))


def pause(seconds, stop):
    until = time.monotonic() + seconds
    while not stop() and time.monotonic() < until:
        time.sleep(min(POLL_S, seconds))


def call(client, request, *, who, stop, watch=None, quiet=600, refused=None, fixed=()) -> Reply:
    """Ask a model once and return its Reply. Never raises.

    `who` goes into the log: "chat", "agent", "reviewer" or "tester". `stop()` says whether to end now. `quiet` is
    how many seconds the server may send nothing. `refused` is the caller's own set of settings that this server has
    refused, so that they are not sent again in the same turn or job ("thoughts": the model's own thinking in the messages).
    `fixed` names settings that must not be left out."""
    watch, refused, reply = _Safely(watch or Watch()), set() if refused is None else refused, Reply()
    url = str(getattr(client, "base_url", "") or getattr(client, "url", "") or "")
    fixed = {*fixed, *(["max_tokens"] if is_anthropic_url(url) else []), *(["provider"] if is_router_url(url) else [])}
    offered = bool(request.get("tools")) and request.get("tool_choice") != "none"
    asked = dict(request, stream=True, stream_options=dict(include_usage=True))
    asker, used, uncapped, kept, cuts, half, bare = _limited(client, quiet), set(), set(), "", 0, "", None
    key = str(getattr(client, "api_key", "") or "")

    def done(end, why="", error=None, **more):
        reply.end, reply.why, reply.error = end, why, error
        reply.__dict__.update(more)
        return reply

    def log(ending, error=None):
        runtime.request(who, request.get("model"), reply.tries, time.monotonic() - begun, part.chars, ending, error, dict(
            pieces=part.pieces, text=len(part.text), thinking=len(part.thinking),
            tool=sum(len(s["arguments"]) for s in part.slots.values()) or sum(map(len, part.drafts.values())), silent=part.silent, unknown=part.unknown))

    def again(kind, words, error=None):
        log(kind, error)
        used.add(kind)
        if words:
            watch.again(kind, words, kept)

    def over(end, why="", error=None, **more):
        """It ends without a whole reply. What had arrived before the second try stays if that one brought nothing."""
        if half and not without_thoughts(part.text):
            more["text"] = half
            watch.piece("text", half[len(kept):])
        return done(end, why, error, **more)

    while True:
        if stop():
            part = _Part()                      # nothing has come of the next try
            return over("stopped", text=kept)
        sent = _without(asked, refused | uncapped, url)
        sent["messages"] = [*(without_thinking(request["messages"]) if "thoughts" in refused else request["messages"]), *reply.added,
                            *([dict(role="assistant", content=kept)] if kept else [])]
        part, error, begun = _Part(), None, time.monotonic()
        reply.sent, reply.started = sent, time.time()
        reply.tries += 1
        watch.opened(sent)
        watch.reading(part.end)
        watch.alive("waiting", 0)
        # A connection on which nothing at all comes times out by itself, with a reason of its own. That goes first.
        stream = _Stream(asker, sent, stop, lambda: part.overdue(quiet and quiet + 1))
        try:
            _receive(stream, part, watch, quiet)
        except Exception as exc:
            error = exc
        finally:
            stream.close()
        if part.first or part.usage:
            watch.spent(sent, part.usage, part.model or str(request.get("model") or ""))
        for k in ("thinking", "finish", "model", "provider", "usage", "prefill", "first", "last"):
            setattr(reply, k, getattr(part, k))
        reply.thoughts = {} if kept or "thoughts" in refused else next(({k: _whole(part.thoughts[k])} for k in THOUGHTS if part.thoughts.get(k)), {})
        text = reply.text = _whole(kept + part.text)
        said = without_thoughts(text)
        if part.first or part.finish:
            reply.heard.append(dict(finish=part.finish, text=part.text, calls=part.calls()))

        if stream.stopped or stop():
            log("stopped")
            return over("stopped")
        before, bare = bare, None
        if error is not None:
            if turned_down(error) and (retry_in(error) is None or "retry" in used):
                if "thoughts" not in used and any(k in m for m in sent["messages"] for k in THOUGHTS):
                    bare = error                # few servers say what they did not like, so the next try is without it
                    refused.add("thoughts")
                    again("thoughts", "The server refused a request with the model's own thinking in it. Trying without.", error)
                    continue
                if before:                      # it was something else, and the first refusal says what
                    refused.discard("thoughts")
                    error = before
            names = _refused(error, sent, url, fixed)
            why = _why(error, quiet, key)
            if names:
                used.discard("thoughts")        # this setting may have hidden that the thinking is refused as well
                if names == {"thinking"} and "level" not in used and not is_router_url(url):
                    remember_reasoning_tiers(url, request.get("model"), parse_reasoning_tiers(str(error)))
                    _, before, to = clamp_thinking_body(sent.get("extra_body"), url, request.get("model"))
                    if to:
                        again("level", level_words(before, to), error)
                        continue
                refused |= names
                again("refused", "" if names == {"stream_options"} else "The server refused %s. Sending the request without it."
                      % " and ".join("the added browser tools" if n == "_browser_activation" else "the setting '%s'" % n
                                     for n in sorted(names)), error)
                continue
            if is_context_overflow_error(str(error)):
                log("full", error)
                return over("full", why, error)
            wait = retry_in(error)
            if wait is not None and "retry" not in used:
                half = text
                again("retry", "Reply interrupted (%s). Trying once more." % why[:200].rstrip("."), error)
                pause(wait, stop)
                continue
            log("failed", error)
            if kept:
                return over("answer", "The reply was cut off by the length limit and could not be continued: " + why, error, finish="length")
            return over("failed", why, error)
        if part.finish in ("content_filter", "error"):
            log("failed")
            return over("failed", "the provider stopped the reply (%s)" % part.finish)
        if part.circling:
            if "circles" in used:
                log("failed")
                return done("failed", "the model went round in circles, twice")
            reply.added += [dict(role="assistant", content=NO_WORDS), dict(role="user", content=CIRCLES)]
            kept = half = ""
            again("circles", "The model went round in circles. Asking once more.")
            continue
        problem = part.unusable(offered)
        if part.slots or without_thoughts(part.text):
            half = ""
        if problem:
            if "broken" in used:
                log("failed")
                return over("failed", "the model's tool request could not be used, twice: " + problem)
            reply.added += [dict(role="assistant", content=(half or text).strip() or NO_TEXT), dict(role="user", content=NOT_RUN % problem)]
            kept = half = ""
            again("broken", "The tool request could not be used: %s. Nothing was run. Asking once more." % problem)
        elif not part.slots and not said:
            if "empty" in used:
                log("failed")
                return over("failed", EMPTY)
            uncapped = {"max_tokens", "max_completion_tokens"} - fixed
            again("empty", "The reply was empty. Asking once more.")
        elif not part.slots and part.finish in _CUT and cuts < CONTINUES:
            kept, cuts, uncapped = text, cuts + 1, {"max_tokens", "max_completion_tokens"} - fixed
            again("length", "The reply reached its length limit. Continuing (%d of %d)." % (cuts, CONTINUES))
        elif half:                              # nothing followed the part that had arrived
            log("answer")
            return over("answer", "the reply was cut off by the length limit", finish="length")
        elif offered and not part.slots and "promise" not in used and _announces_pending_action(text):
            reply.added += [dict(role="assistant", content=text), dict(role="user", content=DANGLING_INTENT_NUDGE)]
            kept = ""
            again("promise", "The reply announced a step and then stopped. Asking for it.")
        else:
            reply.finish = part.finish or "stop"
            log("tools" if part.slots else "answer")
            if part.slots:
                return done("tools", calls=part.calls())
            return done("answer", "the reply was cut off by the length limit" if part.finish in _CUT else "")
